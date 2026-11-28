"""Shared authentication: one Cognito user pool for every MCP server."""

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cognito as cognito
from cdk_nag import NagSuppressions
from constructs import Construct

from config import RESOURCE_SERVER_ID, ServerSpec


class AuthStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        servers: list[ServerSpec],
        callback_urls: list[str],
        domain_prefix: str,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.user_pool = cognito.UserPool(
            self,
            "UserPool",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            standard_attributes=cognito.StandardAttributes(
                email=cognito.StandardAttribute(required=True, mutable=False)
            ),
            mfa=cognito.Mfa.REQUIRED,
            mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            password_policy=cognito.PasswordPolicy(
                min_length=14,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=True,
            ),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # One scope per MCP server: the gateway enforces "this token may call
        # this server" without the servers doing any auth themselves.
        scopes = [
            cognito.ResourceServerScope(
                scope_name=s.scope_name,
                scope_description=s.description or f"Invoke the {s.name} MCP server",
            )
            for s in servers
        ]
        self.resource_server = self.user_pool.add_resource_server(
            "ResourceServer", identifier=RESOURCE_SERVER_ID, scopes=scopes
        )
        self.scopes: dict[str, str] = {s.name: s.full_scope for s in servers}

        self.domain = self.user_pool.add_domain(
            "Domain",
            cognito_domain=cognito.CognitoDomainOptions(domain_prefix=domain_prefix),
        )

        # Public client, authorization code + PKCE (no client secret).
        oauth_scopes = [cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL] + [
            cognito.OAuthScope.resource_server(self.resource_server, scope) for scope in scopes
        ]
        self.client = self.user_pool.add_client(
            "McpClient",
            generate_secret=False,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=oauth_scopes,
                callback_urls=callback_urls,
            ),
            access_token_validity=Duration.hours(1),
            id_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(30),
            prevent_user_existence_errors=True,
            enable_token_revocation=True,
        )

        NagSuppressions.add_resource_suppressions(
            self.user_pool,
            [
                {
                    "id": "AwsSolutions-COG8",
                    "reason": "Cognito Plus tier is a paid upgrade. Enable it "
                    "(feature_plan=PLUS) for production workloads that need "
                    "threat protection; MFA is already required.",
                }
            ],
        )

        CfnOutput(self, "UserPoolId", value=self.user_pool.user_pool_id)
        CfnOutput(self, "ClientId", value=self.client.user_pool_client_id)
        CfnOutput(
            self,
            "AuthorizationEndpoint",
            value=f"https://{domain_prefix}.auth.{self.region}.amazoncognito.com/oauth2/authorize",
        )
        CfnOutput(
            self,
            "TokenEndpoint",
            value=f"https://{domain_prefix}.auth.{self.region}.amazoncognito.com/oauth2/token",
        )
