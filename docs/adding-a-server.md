# Adding an MCP server

1. Copy the example:

   ```bash
   cd serverless-mcp-gateway
   cp -r servers/example_server servers/my_server
   ```

2. Edit `servers/my_server/handler.py` and define tools with `@server.tool(...)`. Dependencies beyond the standard library and `mcp_lite` must be vendored into the folder (or added as a layer).

3. Register it in `config.py`:

   ```python
   SERVERS = [
       # ...existing entries...
       ServerSpec(
           name="my-server",  # route /my-server/mcp, scope mcp/my-server.invoke
           code_path="servers/my_server",
           description="What it does",
           environment={"TABLE_NAME": "..."},
       ),
   ]
   ```

4. Add tests under `tests/` and run `make test`. The CDK assertions check that every registered server has a JWT-protected route with its own scope.

5. Deploy with `make deploy`. Existing users must request the new scope (`mcp/my-server.invoke`) in their next authorization request.

## IAM for your server

`McpServer` exposes `.function`, so grant access where you create it:

```python
servers = ServersStack(...)
table.grant_read_data(servers.servers["my-server"].function)
```
