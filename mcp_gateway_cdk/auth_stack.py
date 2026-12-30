"""``{prefix}-auth``: one Cognito user pool for every MCP server."""

from __future__ import annotations

from urllib.parse import quote

from aws_cdk import Acknowledgment, Aws, CfnOutput, Duration, Fn, RemovalPolicy, Stack, Validations
from aws_cdk import aws_cognito as cognito
from cdk_nag import NagSuppressions
from constructs import Construct

from mcp_gateway_cdk.config import GatewayConfig
from mcp_gateway_cdk.constants import INVOKE_SCOPE
from mcp_gateway_cdk.servers import ServerSpec
from mcp_gateway_cdk.waf import add_user_pool_waf


class AuthStack(Stack):
    """User pool (Essentials, managed login), one resource server per MCP server, one public client,
    the groups servers restrict access to, and the policy that lets Claude identify itself.

    Resource server identifiers come from config (``https://{domain}/{name}/mcp``),
    so this stack never depends on the gateway stack.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        config: GatewayConfig,
        servers: list[ServerSpec],
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        domain_prefix = config.cognito_domain_prefix or Fn.join("-", [config.name_prefix, Aws.ACCOUNT_ID])
        self.user_pool = cognito.UserPool(
            self,
            "UserPool",
            feature_plan=cognito.FeaturePlan.ESSENTIALS,
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            standard_attributes=cognito.StandardAttributes(
                email=cognito.StandardAttribute(required=True, mutable=True)
            ),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            mfa=cognito.Mfa.REQUIRED,
            mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False, email=False),
            password_policy=cognito.PasswordPolicy(
                min_length=14,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=True,
                temp_password_validity=Duration.days(3),
            ),
            # A passkey can replace the password and the TOTP code. Cognito requires a second kind of
            # first factor next to it, and a passkey can only be added after signing in another way.
            sign_in_policy=cognito.SignInPolicy(
                allowed_first_auth_factors=cognito.AllowedFirstAuthFactors(password=True, passkey=True)
            ),
            passkey_relying_party_id=f"{domain_prefix}.auth.{self.region}.amazoncognito.com",
            passkey_user_verification=cognito.PasskeyUserVerification.REQUIRED,
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,
        )
        # Without this a passkey counts as one factor, which a pool that requires MFA refuses.
        self.user_pool.node.default_child.web_authn_factor_configuration = (
            "MULTI_FACTOR_WITH_USER_VERIFICATION"
        )
        NagSuppressions.add_resource_suppressions(
            self.user_pool,
            [
                {
                    "id": "AwsSolutions-COG8",
                    "reason": "The Plus feature plan (threat protection) is a paid upgrade. Essentials is "
                    "the minimum plan for resource indicators, CIMD and DCR and is deliberate; MFA "
                    "(TOTP) is required for every user and self sign-up is off.",
                },
            ],
        )

        if config.enable_user_pool_waf:
            add_user_pool_waf(self, self.user_pool)

        # The groups named in any server's `allowed_groups`. Membership is managed by hand.
        for group in sorted({g for spec in servers for g in spec.allowed_groups}):
            cognito.CfnUserPoolGroup(
                self,
                f"Group-{group}",
                user_pool_id=self.user_pool.user_pool_id,
                group_name=group,
                description="May use the MCP servers that list this group in allowed_groups",
            )

        # One resource server per MCP server. The identifier is the server's
        # canonical URL so it can be the RFC 8707 `resource` (and token `aud`).
        self.scopes: dict[str, str] = {}
        oauth_scopes = [cognito.OAuthScope.OPENID]
        self.resource_servers: dict[str, cognito.UserPoolResourceServer] = {}
        for spec in servers:
            scope_defs = [
                cognito.ResourceServerScope(
                    scope_name=INVOKE_SCOPE,
                    scope_description=f"Invoke the {spec.name} MCP server",
                )
            ] + [
                cognito.ResourceServerScope(scope_name=extra, scope_description=f"{spec.name}: {extra}")
                for extra in spec.scopes
            ]
            server = self.user_pool.add_resource_server(
                f"ResourceServer-{spec.name}",
                identifier=config.resource_url(spec.name),
                user_pool_resource_server_name=f"{config.name_prefix}-{spec.name}",
                scopes=scope_defs,
            )
            self.resource_servers[spec.name] = server
            self.scopes[spec.name] = config.scope(spec.name)
            oauth_scopes += [cognito.OAuthScope.resource_server(server, s) for s in scope_defs]

        self.domain = self.user_pool.add_domain(
            "Domain",
            cognito_domain=cognito.CognitoDomainOptions(domain_prefix=domain_prefix),
            managed_login_version=cognito.ManagedLoginVersion.NEWER_MANAGED_LOGIN,
        )

        # Pre-registered public client: authorization code grant, no secret.
        # Clients must use PKCE (MCP requires it of clients).
        self.client = self.user_pool.add_client(
            "McpClient",
            user_pool_client_name=f"{config.name_prefix}-mcp-client",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(user=True, user_srp=True),  # user: the sign-in that offers passkeys
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=oauth_scopes,
                callback_urls=config.callback_urls,
                logout_urls=config.logout_urls or None,
            ),
            access_token_validity=Duration.minutes(config.access_token_minutes),
            id_token_validity=Duration.minutes(config.id_token_minutes),
            refresh_token_validity=Duration.days(config.refresh_token_days),
            enable_token_revocation=True,
            prevent_user_existence_errors=True,
        )

        # Clients that publish a metadata document (Claude does) sign in with its URL as their
        # client ID. Only the listed URLs are accepted. Token lifetimes and scopes come from the
        # client above; redirect URIs come from the document.
        if config.client_metadata_urls:
            policy = cognito.CfnCIMDPolicy(
                self,
                "ClientMetadataPolicy",
                user_pool_id=self.user_pool.user_pool_id,
                client_id=self.client.user_pool_client_id,
                policy_name=f"{config.name_prefix}-clients",
                url_patterns=config.client_metadata_urls,
            )
            # Apps that turn CDK's validation warnings into errors could not synthesize otherwise.
            Validations.of(policy).acknowledge(
                Acknowledgment(
                    id="CloudFormation-Validate::F3006",
                    reason="AWS::Cognito::CIMDPolicy is newer than the resource list in cdk-lib's validator.",
                )
            )

        branding = cognito.CfnManagedLoginBranding(
            self,
            "ManagedLoginBranding",
            user_pool_id=self.user_pool.user_pool_id,
            client_id=self.client.user_pool_client_id,
            use_cognito_provided_values=True,
        )
        branding.node.add_dependency(self.domain)

        self.issuer = self.user_pool.user_pool_provider_url  # starts with https://
        self.login_url = self.domain.base_url()
        CfnOutput(self, "UserPoolId", value=self.user_pool.user_pool_id)
        CfnOutput(self, "ClientId", value=self.client.user_pool_client_id)
        CfnOutput(self, "Issuer", value=self.issuer)
        CfnOutput(self, "AuthorizeEndpoint", value=f"{self.login_url}/oauth2/authorize")
        CfnOutput(
            self,
            "AddPasskeyUrl",
            description="Open in the browser you just signed in with, to add a passkey",
            value=f"{self.login_url}/passkeys/add?client_id={self.client.user_pool_client_id}"
            f"&redirect_uri={quote(config.callback_urls[-1], safe='')}",
        )
        CfnOutput(self, "TokenEndpoint", value=f"{self.login_url}/oauth2/token")
