# MCPEngineering

MCPEngineering is a hands-on Python project for exploring the Model Context
Protocol (MCP). It demonstrates using existing MCP servers, implementing a
custom MCP server, connecting clients over stdio and Streamable HTTP, and
orchestrating discovered tools with GPT-4o. The Insurance scenario also
demonstrates password authentication, JWT validation, role-based tool access,
customer ownership checks, bounded retries, and audit logging.

The insurance data is fictional and intended for local engineering exercises,
not for real insurance or identity workflows.

## 1. Project overview

The project contains three MCP scenarios:

1. A VS Code-configured local filesystem MCP server using stdio.
2. Direct and GPT-4o-driven clients for a remote GitHub MCP endpoint using
   Streamable HTTP.
3. A custom Insurance MCP server, authenticated with JWTs and protected by
   tool-level and customer-record authorization.

Shared Python utilities provide MCP Streamable HTTP connections, LLM
initialization, tool discovery/execution, authentication, runtime configuration,
and logging.

## 2. Implemented MCP scenarios

### Scenario 1 — Local filesystem MCP

`.vscode/mcp.json` configures the existing
`@modelcontextprotocol/server-filesystem` package as a VS Code MCP server. VS
Code launches it through `cmd`/`npx` using **stdio**. The configured server is
given the workspace folder as its allowed root.

VS Code acts as the MCP host/client: it starts the server, discovers its tools,
and sends tool requests and receives results over stdio. There is no
repository-owned Python filesystem client; discovery and execution are performed
through VS Code's MCP controls and chat experience. The configuration is
workspace-relative and does not include an additional machine-specific path.

### Scenario 2 — Remote GitHub MCP

Both clients connect to a separately hosted GitHub MCP endpoint supplied by
`GITHUB_MCP_URL`. The shared connection utility uses **Streamable HTTP** and
sends `GITHUB_TOKEN` as a Bearer authorization header.

- `clients/github_client.py` is the direct MCP client. It discovers available
  tools and demonstrates calls such as retrieving the current GitHub identity,
  listing repository branches, and reading a file.
- `clients/github_llm_client.py` uses **GPT-4o** to select tools from the
  discovered schemas. Its read-only allowlist prevents execution of tools not
  explicitly approved by the client.

The project consumes a remote GitHub MCP service; it does not provision or
implement that service. Configure a reachable endpoint and a token with only the
permissions required by the selected read operations.

### Scenario 3 — Custom Insurance MCP

`servers/insurance_server.py` implements an Insurance MCP server over
**Streamable HTTP**. By default it binds to `127.0.0.1:8080`, exposes MCP at
`/mcp`, and registers `POST /auth/login`.

The server loads fictional identities, policies, claims, and premiums from
`data/`. Claims refer to policies; policies refer to customers; premiums refer
to policies. These relationships are used to resolve record ownership.

- `clients/insurance_client.py` logs in, discovers tools, and directly invokes
  `get_policy_status`.
- `clients/insurance_llm_client.py` authenticates first, then asks for an
  insurance query and uses GPT-4o to select among its four allowlisted tools.

| Tool | Responsibility |
| --- | --- |
| `get_policy_status` | Return the status of a policy. |
| `get_policy_details` | Return the policy record, including coverage and dates. |
| `get_claim_status` | Return a claim's processing status after resolving its policy owner. |
| `get_premium_details` | Return premium and payment details for a policy. |

## 3. Architecture

### Overall architecture

```mermaid
flowchart LR
  subgraph FS["1. Local filesystem MCP"]
    VSCode["VS Code MCP host/client"] <-->|"stdio"| FSserver["Filesystem MCP server (npx)"]
    FSserver --> Roots["Configured local roots"]
  end

  subgraph GH["2. Remote GitHub MCP"]
    GHdirect["Direct GitHub client"] --> GHconnect["Shared Streamable HTTP connection"]
    GHllm["GPT-4o GitHub client"] --> GHconnect
    GHconnect --> GHremote["Remote GitHub MCP endpoint"]
    GHremote --> GHtools["Discovered GitHub tools"]
  end

  subgraph INS["3. Custom Insurance MCP"]
    User["User"] --> InsClient["Direct or GPT-4o Insurance client"]
    InsClient -->|"email/password"| Login["POST /auth/login"]
    Login --> Auth["Identity and password verification"]
    Auth -->|"JWT returned to client"| InsClient
    InsClient -->|"Bearer JWT, Streamable HTTP"| InsServer["Insurance MCP server"]
    InsServer --> InsData["Synthetic JSON datasets"]
  end
```

### LLM-driven discovery and execution

```mermaid
flowchart LR
  MCP["MCP server"] -->|"list_tools"| Schemas["Discovered tool names and schemas"]
  Schemas --> Convert["Convert schemas to LLM tool definitions"]
  Convert --> Model["GPT-4o selects a tool"]
  Model --> Args["Extract JSON arguments"]
  Args --> Allowlist{"Client tool allowlist"}
  Allowlist -->|"approved"| Call["Call MCP tool"]
  Allowlist -->|"rejected"| Fail["Return sanitized failure"]
  Call --> Result{"MCP result"}
  Result -->|"success"| Final["Send authorized result to GPT-4o"]
  Final --> Answer["Display final response"]
  Result -->|"error"| Fail
  Fail -.->|"No factual follow-up generation"| Answer
```

On an MCP tool failure, the orchestrator returns a sanitized permission,
invalid-input, or temporary-service message. It does not feed the failure back
to the LLM to generate a business answer.

### Insurance authentication and JWT lifecycle

```mermaid
sequenceDiagram
  actor User
  participant Client
  participant Login as POST /auth/login
  participant Auth as Authentication service
  participant Token as JWT token service
  participant MCP as Protected /mcp endpoint
  participant Verify as Token verifier

  User->>Client: Enter email and password
  Client->>Login: HTTPS/HTTP JSON login request
  Login->>Auth: Match active identity and verify PBKDF2 hash
  Auth-->>Login: Verified identity and role
  Login->>Token: Generate signed access token
  Token-->>Client: access_token and Bearer token type
  Client->>MCP: Tool request with Authorization: Bearer JWT
  MCP->>Verify: Validate signature and required claims
  Verify-->>MCP: Verified subject and role
  MCP-->>MCP: Set request-scoped authenticated identity
```

The local example uses HTTP on loopback; production deployments must use
HTTPS. Passwords and JWTs remain out of LLM prompts and tool arguments.

### Tool-level and data-level authorization

```mermaid
flowchart TD
  Request["Authenticated MCP tool request"] --> Identity["Read verified request-scoped identity"]
  Identity --> ToolCheck{"Role permits requested tool?"}
  ToolCheck -->|"No / invalid policy configuration"| Deny["Sanitized MCP error"]
  ToolCheck -->|"Yes"| Validate["Validate policy or claim ID"]
  Validate --> Lookup["Resolve record and policy/customer relationship"]
  Lookup --> OwnerCheck{"Data access allowed for user, role and owner?"}
  OwnerCheck -->|"No / missing relationship"| Deny
  OwnerCheck -->|"Yes"| Business["Return requested business information"]
```

The tool permission decorator checks the role from verified authentication
context. The Insurance server then resolves ownership and applies the data-level
rule before returning record content.

## 4. Security implementation

### Authentication and credentials

- `POST /auth/login` authenticates active customers and support agents by
  case-insensitive email match.
- Passwords are checked using PBKDF2-HMAC-SHA256 with 600,000 iterations and
  unique per-record salts. `data/credentials.json` stores hashes and salts, not
  plaintext passwords.
- Successful login returns a signed HS256 JWT. Validation requires the
  signature, expiration, issuer, audience, issued-at, subject, and role claims.
- JWT generation and validation both require `JWT_SECRET_KEY` to contain at
  least 32 UTF-8 bytes.
- The MCP SDK's verified identity is request-scoped. Server tools do not trust
  identity or role values from tool arguments, prompts, or the LLM.
- Clients request passwords using `getpass`; the JWT is held in memory and is
  not sent to the LLM.

### Role and record access

Tool permissions are configured in `config/role_permissions.json`; the
configuration is validated and fails closed if missing or malformed.

| Role | Policy status | Policy details | Claim status | Premium details |
| --- | --- | --- | --- | --- |
| `customer` | Allowed | Allowed | Allowed | Allowed |
| `support_agent` | Allowed | Allowed | Allowed | Denied |

Customers may access only records owned by their customer identity. Support
agents may access customer policies and claims through their permitted tools;
premium access remains denied by tool-level RBAC. Invalid IDs, missing records,
broken entity relationships, and customer ownership denials use a uniform
sanitized record error to reduce record enumeration.

Configuration values and API credentials are read from environment variables.
`.env.example` contains placeholders only, while `.gitignore` excludes `.env`
and generated logs.

## 5. Reliability and observability

- Policy IDs must match `POL` plus four digits; claim IDs must match `CLM` plus
  four digits. Invalid identifiers and missing or unauthorized records do not
  return business data.
- Unexpected tool failures are converted to generic MCP errors; internal
  exceptions, response bodies, prompts, and business records are not logged.
- Authentication retries are bounded and use exponential backoff for selected
  transient failures. HTTP 401 responses are not retried.
- OpenAI retry count is configurable and uses the SDK's retry/backoff behavior.
  MCP tool calls are not blindly retried when their outcome may be uncertain;
  Streamable HTTP event resumption remains SDK-managed.
- MCP, authentication, and LLM timeouts are configurable. Defaults and bounds
  are listed in the configuration table below.
- `utils/logging_config.py` writes JSON-line application events to
  `logs/application.log` and security events to `logs/security-audit.log`. Both
  files rotate at 1 MB and retain five backups.
- Audit entries include UTC timestamps, request IDs, verified identity/role
  when available, tool and validated record IDs, authorization decisions,
  outcomes, and execution duration.
- Request IDs use context-local state to avoid sharing identity between
  concurrent requests. Correlation is not yet continuous across every client,
  server, and SDK event.
- Log fields are sanitized and token-like values are redacted. Passwords,
  password hashes, salts, JWTs, signing secrets, API keys, authorization
  headers, full prompts, and business record bodies are not intentionally
  logged.

## 6. Technology stack

| Technology | Version / source |
| --- | --- |
| Python | `>=3.13` (`pyproject.toml`) |
| MCP Python SDK (`mcp[cli]`) | `>=2.3.0`; locked at `2.3.0` |
| OpenAI Python SDK | `>=3.65.0`; locked at `3.65.0` |
| PyJWT | `>=2.15.1`; locked at `2.15.1` |
| `httpx2` | `>=2.18.0`; direct dependency, locked at `2.18.0` |
| `python-dotenv` | `>=1.2.4`; direct dependency, locked at `1.2.4` |
| Starlette | Locked at `1.10.0`; used by MCP server HTTP routes |
| `uv` | Project and lockfile workflow |
| Node.js / npm / `npx` | Required to launch the configured filesystem MCP server |
| GPT-4o | Model selected in both LLM client scripts |

The direct Python dependencies are declared in `pyproject.toml`; exact
resolution is recorded in `uv.lock`. The filesystem MCP package is launched by
`npx` and is not pinned in the Python lockfile.

## 7. Project directory structure

Generated files, virtual environments, logs, and caches are omitted.

```text
MCPEngineering/
├── .env.example
├── .gitignore
├── README.md
├── .vscode/
│   └── mcp.json                  # VS Code filesystem MCP server (stdio)
├── clients/
│   ├── github_client.py          # Direct remote GitHub MCP client
│   ├── github_llm_client.py      # GPT-4o GitHub tool orchestration
│   ├── insurance_client.py       # Direct authenticated Insurance client
│   └── insurance_llm_client.py   # GPT-4o Insurance tool orchestration
├── config/
│   └── role_permissions.json    # Role-to-tool permissions
├── data/
│   ├── claims.json
│   ├── credentials.json         # PBKDF2 hashes and salts only
│   ├── customers.json
│   ├── policies.json
│   ├── premiums.json
│   └── support_agents.json
├── security/
│   ├── __init__.py
│   ├── auth_middleware.py
│   ├── auth_routes.py
│   ├── auth_service.py
│   ├── authorization_service.py
│   ├── password_utils.py
│   ├── token_service.py
│   └── token_validator.py
├── servers/
│   └── insurance_server.py       # Custom authenticated MCP server
├── utils/
│   ├── __init__.py
│   ├── auth_client.py
│   ├── llm_client.py
│   ├── logging_config.py
│   ├── mcp_connection.py
│   ├── mcp_orchestrator.py
│   └── runtime_config.py
├── mcp_test.txt                  # Small local MCP test-output artifact
├── pyproject.toml
└── uv.lock
```

## 8. Setup and configuration

### Prerequisites

Install Python 3.13 or later, `uv`, and (for the filesystem scenario) Node.js
with npm/npx. For example, on Windows with WinGet:

```powershell
winget install --id Python.Python.3.13 --exact
winget install --id astral-sh.uv --exact
winget install --id OpenJS.NodeJS.LTS --exact
```

Open a new PowerShell window after installation and verify:

```powershell
python --version
uv --version
node --version
npx --version
```

### Install the project

```powershell
Set-Location C:\path\to\MCPEngineering
uv sync
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Replace placeholders with values from your approved secret source. Do not
commit `.env`. Use a randomly generated `JWT_SECRET_KEY` of at least 32 UTF-8
bytes. The example GitHub endpoint uses `example.invalid` and must be replaced
with a reachable remote GitHub MCP server URL. `OPENAI_API_KEY` is needed only
for the GPT-4o clients.

### Environment variables

| Variable | Required / default | Purpose |
| --- | --- | --- |
| `GITHUB_MCP_URL` | Required for GitHub clients | Remote GitHub MCP Streamable HTTP endpoint. |
| `GITHUB_TOKEN` | Required for GitHub clients | Bearer token for the remote GitHub MCP endpoint. |
| `OPENAI_API_KEY` | Required for LLM clients | OpenAI API authentication. |
| `INSURANCE_AUTH_URL` | Required; example `http://127.0.0.1:8080/auth/login` | Insurance login endpoint. |
| `INSURANCE_MCP_URL` | Required; example `http://127.0.0.1:8080/mcp` | Insurance Streamable HTTP endpoint. |
| `JWT_SECRET_KEY` | Required; minimum 32 bytes | HS256 signing and validation secret. |
| `JWT_ISSUER` | Required | Expected JWT issuer. |
| `JWT_AUDIENCE` | Required | Expected JWT audience. |
| `JWT_EXPIRY_MINUTES` | Required; example `60` | Token lifetime in minutes. |
| `AUTH_HTTP_TIMEOUT_SECONDS` | `15` (0.1–300) | Login HTTP timeout. |
| `AUTH_HTTP_RETRIES` | `2` (0–5) | Bounded retries for selected transient login failures. |
| `AUTH_RETRY_BASE_DELAY_SECONDS` | `0.25` (0.05–5) | Exponential retry base delay; each delay is capped. |
| `MCP_CONNECT_TIMEOUT_SECONDS` | `30` (0.1–3600) | MCP HTTP connection/operation timeout. |
| `MCP_READ_TIMEOUT_SECONDS` | `300` (0.1–3600) | MCP streaming read timeout. |
| `OPENAI_TIMEOUT_SECONDS` | `600` (0.1–3600) | OpenAI read, write, and pool timeout. |
| `OPENAI_CONNECT_TIMEOUT_SECONDS` | `5` (0.1–300) | OpenAI connection timeout. |
| `OPENAI_MAX_RETRIES` | `2` (0–5) | OpenAI SDK retry limit. |

### Start the Insurance server

In one PowerShell window:

```powershell
uv run python .\servers\insurance_server.py
```

Keep the server running. It serves the local auth route and MCP endpoint on
`127.0.0.1:8080` by default.

### Run the clients

Use separate PowerShell windows as needed:

```powershell
# Direct Insurance MCP client; prompts for email and hidden password
uv run python .\clients\insurance_client.py

# GPT-4o Insurance client; authenticates before prompting for a query
uv run python .\clients\insurance_llm_client.py

# Direct remote GitHub MCP client
uv run python .\clients\github_client.py

# GPT-4o remote GitHub MCP client
uv run python .\clients\github_llm_client.py
```

For the filesystem scenario, open the workspace in VS Code and start or
restart the `filesystem` server from VS Code's MCP controls. The configured
server is launched through `npx` and is limited to the workspace root. Add only
intentional, portable allowed roots if your workflow requires more access.

## 9. Example usage

### Natural-language requests

Examples for the Insurance GPT-4o client:

- “What is the status of my policy `<owned-policy-id>`?”
- “Show the details of my policy `<owned-policy-id>`.”
- “What is the processing status of claim `<claim-id>`?”
- “When is the next payment due for my policy `<owned-policy-id>`?”

Use record IDs from the local synthetic datasets. A customer request for
another customer's policy, claim, or premium is denied. A support agent can
request policy and claim information across customers, but a premium request is
denied by RBAC.

For the GitHub GPT-4o client, the current prompt asks for five branches from
Microsoft's Playwright repository. Its allowlist is read-only.

### Direct Insurance tool call

After obtaining an access token through `utils.auth_client.login`, a client can
connect and call a tool directly:

```python
async with connect_mcp_server(
    mcp_url,
    headers={"Authorization": f"Bearer {access_token}"},
) as client:
    result = await client.call_tool(
        "get_policy_status",
        {"policy_id": "POL1001"},
    )
    if result.is_error:
        print("Request denied or record unavailable.")
    else:
        for item in result.content:
            if hasattr(item, "text"):
                print(item.text)
```

`POL1001` is the direct client's sample ID; use a record appropriate to the
authenticated identity. The same call made by a customer for another
customer's policy returns an error, not policy data. A support-agent call to
`get_premium_details` returns a permission error. Unknown and unauthorized
record IDs use the same sanitized record error.

## 10. Verification

There is no dedicated automated test framework or CI/CD pipeline in this
project. Development verification has been performed manually and with
temporary, non-persisted checks:

- Python syntax/import checks and workspace diagnostics.
- Offline authentication checks for both identity roles, incorrect passwords,
  inactive identities, and cross-user credential combinations.
- Mocked transient HTTP failures, bounded auth retries, no retry for HTTP 401,
  OpenAI SDK retry behavior, and LLM failure handling without a fabricated
  factual answer.
- Local authenticated Streamable HTTP calls for all four Insurance tools,
  customer ownership denial, support-agent permissions, unknown/invalid
  records, and concurrent identity isolation.
- Tool discovery/schema checks and audit/log checks for successful and denied
  decisions, rotation settings, and absence of known secrets in generated logs.

These checks do not make live OpenAI or GitHub API calls. Live remote GitHub and
OpenAI connectivity must be verified separately with valid local configuration.

## 11. Current limitations

- This is a local engineering example backed by synthetic JSON data, not a
  production identity system or insurance data service.
- The Insurance server defaults to loopback HTTP. Use HTTPS and a hardened
  deployment boundary before exposing any endpoint beyond local development.
- Secrets are read from environment variables. Production should use managed
  secret storage, controlled rotation, and separate credentials per environment.
- JWT revocation/refresh and login rate limiting are not implemented.
- Audit logs are local rotating files; centralized collection, access controls,
  retention policy, and tamper resistance need production design.
- Request IDs are context-local, but end-to-end correlation across client,
  server, and third-party SDK events is incomplete.
- Support-agent access to policies and claims is intentionally broad in this
  example; premium details remain restricted.
- The remote GitHub MCP endpoint is external and must be supplied by the user.
- The filesystem package is launched by `npx` without a pinned package version.

## 12. Roadmap

**WebMCP** is the next planned enhancement. It is not implemented in the
current project.
