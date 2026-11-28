# Client registration

The MCP authorization spec prefers OAuth 2.0 Dynamic Client Registration (RFC 7591) so clients can self-register. **Cognito does not implement it.** Options:

1. **Pre-registered client (default).** This repo creates one public client with authorization code + PKCE. Give its client ID and the `AuthorizationEndpoint` / `TokenEndpoint` outputs to your MCP client. Add the client's redirect URI via the `callback_urls` context value:

   ```bash
   npx --yes aws-cdk@2 deploy --all -c callback_urls='["https://client.example.com/callback"]'
   ```

2. **Registration shim.** Add a small Lambda behind a `POST /register` route that validates a trusted credential, calls `cognito-idp:CreateUserPoolClient`, and returns the RFC 7591 response. Not included here because it widens the attack surface (an unauthenticated or weakly authenticated registration endpoint lets anyone mint clients).

3. **Different authorization server.** If DCR is a hard requirement, front the same API with an IdP that supports it and point the JWT authorizer's issuer there.
