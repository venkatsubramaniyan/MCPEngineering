# MCPEngineering

MCPEngineering is a hands-on Python project for exploring the Model Context
Protocol (MCP), native browser WebMCP, and GPT-4o tool orchestration. It
includes four scenarios: local filesystem MCP, remote GitHub MCP, a custom
authenticated Insurance MCP server, and an Insurance WebMCP application.

Insurance records are synthetic local development data. They are not intended
for real insurance, identity, or financial workflows.

## Scenarios at a glance

| Scenario | Transport and entry point | What it demonstrates |
| --- | --- | --- |
| 1. Local filesystem MCP | VS Code MCP configuration; stdio | Launch an existing filesystem MCP server scoped to the workspace. |
| 2. Remote GitHub MCP | Streamable HTTP; Python clients | Connect to a separately hosted GitHub MCP endpoint, with a read-only LLM allowlist. |
| 3. Custom Insurance MCP | Streamable HTTP; port `8080` | Authenticate with JWT, discover role-filtered tools, and enforce tool and record permissions. |
| 4. Insurance WebMCP | FastAPI and same-origin browser app; port `8000` | Register native browser tools, select with GPT-4o on the server, execute in the browser, and generate a disclosed final answer. |

## Architecture

### Four scenarios

```mermaid
flowchart LR
  subgraph FS["1. Local filesystem MCP"]
    VSCode["VS Code MCP host"] <-->|"stdio"| FSserver["Filesystem server via npx"]
    FSserver --> Root["Workspace root"]
  end

  subgraph GH["2. Remote GitHub MCP"]
    GHdirect["Direct GitHub client"] --> GHconn["Shared MCP HTTP connection"]
    GHllmclient["GPT-4o GitHub client"] --> GHcore["Shared orchestration core"]
    GHcore --> GHconn
    GHconn <-->|"Streamable HTTP + Bearer token"| GHserver["Remote GitHub MCP"]
  end

  subgraph IMCP["3. Custom Insurance MCP"]
    User1["User"] --> Login1["POST /auth/login"]
    Login1 --> Token1["Signed JWT"]
    Token1 --> MCPclient["Direct or GPT-4o MCP client"]
    MCPclient <-->|"Streamable HTTP /mcp"| MCPserver["Insurance MCP server :8080"]
    MCPserver --> Service1["Shared InsuranceService"]
  end

  subgraph WEB["4. Insurance WebMCP"]
    Browser["Browser UI + native WebMCP"] -->|"same origin"| API["FastAPI :8000"]
    API --> Service2["Shared InsuranceService"]
    API --> LLM["GPT-4o"]
    Browser <-->|"REST + Bearer JWT"| API
  end
```

### Shared Insurance domain, separate transport orchestration

```mermaid
flowchart TD
  Policy["role_permissions.json"] --> Permission["Shared permission service"]
  Descriptions["Canonical Insurance descriptions"] --> MCPtools["MCP tool definitions"]
  Descriptions --> BrowserTools["Native WebMCP tool definitions"]

  MCP["Verified MCP identity"] --> MCPfilter["Role-filtered MCP discovery"]
  MCPfilter --> MCPclient["MCP client discovery and local allowlist"]
  MCPclient --> Core["orchestration_core.py"]
  Core --> MCPselect["GPT-4o selection and schema/argument validation"]
  MCPselect --> MCPadapter["mcp_orchestrator.py"]
  MCPadapter --> MCPserver["Insurance MCP execution"]

  Browser["Native WebMCP discovery"] --> API["Authenticated FastAPI request"]
  API --> Webadapter["webmcp_orchestrator.py"]
  Webadapter --> Webfilter["Validate definitions, filter by verified role"]
  Webfilter --> Core
  Webadapter --> BrowserExec["Browser-native executeTool"]
  BrowserExec --> API

  MCPserver --> Service["Shared InsuranceService"]
  API --> Service
  Service --> RecordAuth["Tool RBAC + record ownership checks"]
  RecordAuth --> Data["Synthetic JSON data"]
```

`services/insurance_service.py` owns Insurance business operations and
data-level authorization. Both the MCP server and FastAPI call this service
with an identity verified by their transport; identities and roles are never
accepted from tool arguments or browser request bodies.

`utils/orchestration_core.py` provides reusable candidate filtering, tool
schema validation, LLM tool selection, argument validation, and diagnostics
derived from the tools actually sent in the model request. The
`utils/mcp_orchestrator.py` and `utils/webmcp_orchestrator.py` adapters retain
transport-specific discovery, execution, result handling, and trust
boundaries. A shared direct-match instruction lets GPT-4o select no tool when
no available tool directly satisfies the request; `tool_choice="auto"` permits
that outcome.

Insurance descriptions are maintained in
`web/insurance-tool-descriptions.json`. The MCP server loads them through
`utils/insurance_tool_descriptions.py`; WebMCP registration fetches the same
file from FastAPI's `/assets` mount. Descriptions state each tool's supported
output and exclusions—for example, policy details explicitly do not contain
premium or claim information.

## Scenario 1 — Local filesystem MCP

`.vscode/mcp.json` configures the existing
`@modelcontextprotocol/server-filesystem` package as a VS Code MCP server over
stdio. VS Code launches it with `npx` and grants it the workspace root as its
allowed directory. VS Code handles tool discovery and invocation; this
repository does not implement a separate Python filesystem client.

Open the workspace in VS Code and start or restart the `filesystem` server
from the MCP controls. Node.js/npm/npx are required. The package is not pinned
in the Python lockfile, and the configured root should remain limited to the
directories intentionally shared with the server.

## Scenario 2 — Remote GitHub MCP

`clients/github_client.py` connects to a separately hosted GitHub MCP service
using `GITHUB_MCP_URL` and `GITHUB_TOKEN`. It demonstrates direct discovery and
read operations. `clients/github_llm_client.py` uses GPT-4o with the shared MCP
orchestrator. Its client-owned read-only allowlist is applied before tools are
sent to the model and checked again before execution; the remote GitHub
service remains responsible for its own authorization.

The GitHub MCP server is external and is neither implemented nor provisioned
here. Use an approved endpoint and a token with only the required permissions.
No live GitHub call is needed for the offline test suite.

## Scenario 3 — Custom Insurance MCP

`servers/insurance_server.py` runs a custom MCP server over Streamable HTTP.
By default it listens on `127.0.0.1:8080`, exposes MCP at `/mcp`, and registers
`/auth/login`. The native server discovery hook filters tools using the role
from the verified, request-scoped JWT identity. Without a verified identity,
discovery returns no tools.

The tools are:

| Tool | Information returned |
| --- | --- |
| `get_policy_status` | The policy status string only. |
| `get_policy_details` | The policy record, including coverage and dates; not premium or claim information. |
| `get_claim_status` | The claim status string only. |
| `get_premium_details` | Premium and payment fields for a policy. |

`clients/insurance_client.py` demonstrates direct authenticated MCP use.
`clients/insurance_llm_client.py` discovers the tools available to the
authenticated user and uses GPT-4o to select from them. MCP selection and
execution use `mcp_orchestrator.py`; the server and `InsuranceService` enforce
authorization again when a tool is invoked.

## Scenario 4 — FastAPI and browser-native WebMCP

`servers/insurance_api.py` serves both the web application and authenticated
REST endpoints on `127.0.0.1:8000`. `/` serves `web/index.html`; `/assets`
serves the frontend modules, styles, and canonical tool-description catalog.
The browser stores the JWT in JavaScript memory only, registers native tools
after login, and removes them on logout.

The authenticated workflow is:

1. The browser discovers native tools with `document.modelContext.getTools()`
   and converts their descriptions and schemas to OpenAI function format.
2. It posts the query and discovered definitions to `POST /agent/select-tool`.
   FastAPI verifies the bearer JWT; `webmcp_orchestrator.py` validates tool
   names and schemas, filters candidates using the verified role, and sends
   only permitted definitions to GPT-4o.
3. The browser resolves the selected native Tool and invokes it through
   `document.modelContext.executeTool()`. Its tool implementation calls the
   corresponding authenticated REST endpoint; it does not bypass backend
   authorization.
4. The browser posts the execution status and result to
   `POST /agent/generate-answer`. The server validates the selected tool and
   role. Failed or denied executions receive deterministic responses without
   an LLM call. Successful browser-reported results are treated as untrusted,
   and generated answers retain a disclaimer that they were not independently
   verified by the server.

REST endpoints:

| Method and path | Purpose |
| --- | --- |
| `POST /auth/login` | Authenticate an identity and issue a bearer JWT. |
| `GET /policies/{policy_id}/status` | Read policy status. |
| `GET /policies/{policy_id}` | Read policy details. |
| `GET /claims/{claim_id}/status` | Read claim status. |
| `GET /policies/{policy_id}/premium` | Read premium details. |
| `POST /agent/select-tool` | Validate definitions, filter by role, and select with GPT-4o. |
| `POST /agent/generate-answer` | Generate a disclosed answer from a successful browser-reported result. |

The UI displays discovered tools, tools and names actually exposed to the LLM,
selection and arguments, and execution outcome. The selector returns exposure
diagnostics even when no tool is selected; it explicitly reports when no LLM
request was made.

## Authentication and authorization

- Login accepts active customers and support agents. Passwords are verified
  using PBKDF2-HMAC-SHA256 with per-record salts and constant-time comparison.
- Tokens are signed with HS256 and validated for signature, expiry, issuer,
  audience, issued-at, subject, and role. `JWT_SECRET_KEY` must be at least
  32 bytes. Keep the secret and all real credentials outside source control.
- The MCP SDK and FastAPI establish identity from a verified bearer token.
  Client-supplied role values and unverified JWT claims are not trusted.
- `config/role_permissions.json` is the shared source for role-to-tool
  permissions. Permission configuration fails closed when invalid or missing.
- Customers may use all four Insurance tools, but can access only records
  owned by their customer identity. Support agents may use policy status,
  policy details, and claim status across customers; premium access is denied.
- `InsuranceService` checks both tool permission and record ownership at
  business execution. Claims are authorized through their associated policy;
  premiums are authorized through their associated policy.
- FastAPI maps missing/invalid authentication to `401`, invalid identifiers
  to `400`, tool permission denial to `403`, and missing or unauthorized
  records to the same `404` response. The MCP transport returns sanitized
  tool errors and does not expose protected record contents.
- Browser tool calls and MCP requests carry the bearer token only to the
  backend. Credentials and JWTs are not sent to GPT-4o or included in tool
  arguments.

The local servers use loopback HTTP. Use HTTPS, managed secrets, credential
rotation, rate limiting, and a hardened deployment boundary before exposing an
application beyond local development.

## Reliability, logging, and diagnostics

`utils/logging_config.py` writes JSON-line application events to
`logs/application.log` and security events to `logs/security-audit.log`. Both
files rotate at 1,000,000 bytes and retain five backups. Request IDs use
context-local state. Audit events record approved metadata such as verified
identity/role, tool name, authorization outcomes, and duration; prompts,
business records, passwords, hashes, JWTs, signing secrets, and API keys are
not intentionally logged.

Timeouts and retries are bounded through `utils/runtime_config.py`. Defaults:

| Variable | Default | Bounds / behavior |
| --- | ---: | --- |
| `AUTH_HTTP_TIMEOUT_SECONDS` | `15` | `0.1–300` seconds. |
| `AUTH_HTTP_RETRIES` | `2` | `0–5`; selected transient failures only; `401` is not retried. |
| `AUTH_RETRY_BASE_DELAY_SECONDS` | `0.25` | `0.05–5` seconds; exponential backoff. |
| `MCP_CONNECT_TIMEOUT_SECONDS` | `30` | `0.1–3600` seconds. |
| `MCP_READ_TIMEOUT_SECONDS` | `300` | `0.1–3600` seconds for streaming reads. |
| `OPENAI_TIMEOUT_SECONDS` | `600` | `0.1–3600` seconds. |
| `OPENAI_CONNECT_TIMEOUT_SECONDS` | `5` | `0.1–300` seconds. |
| `OPENAI_MAX_RETRIES` | `2` | `0–5`; OpenAI SDK retry limit. |

The MCP SDK manages Streamable HTTP session behavior. Insurance tool outcomes
are not blindly retried when completion may be uncertain. SDK retry and
reconnection notifications are reduced to safe application events. Errors
returned to users are sanitized rather than exposing internal exceptions.

Traditional MCP prints discovered and LLM-exposed tool counts and names, and
whether an LLM request was made. Its console diagnostics do **not** explicitly
confirm no-tool execution in the restricted-premium regression scenario.
WebMCP's UI displays discovery, actual server-reported LLM exposure, selected
arguments, and execution outcome.

## Setup and dependencies

Prerequisites: Python 3.13 or later and `uv`. Node.js/npm/npx are additionally
needed for the filesystem server. WebMCP requires a browser that supports the
native WebMCP API.

From PowerShell:

```powershell
Set-Location C:\path\to\MCPEngineering
uv sync
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Configure `.env` locally from an approved secret source. Required settings
depend on the scenario:

| Variables | Used by |
| --- | --- |
| `JWT_SECRET_KEY`, `JWT_ISSUER`, `JWT_AUDIENCE`, `JWT_EXPIRY_MINUTES` | Insurance MCP and FastAPI authentication. |
| `INSURANCE_AUTH_URL`, `INSURANCE_MCP_URL` | Direct and LLM-driven Insurance MCP clients. |
| `OPENAI_API_KEY` | GPT-4o clients and FastAPI WebMCP orchestration. |
| `GITHUB_MCP_URL`, `GITHUB_TOKEN` | Remote GitHub MCP clients. |
| Timeout/retry variables in the table above | Optional bounded runtime tuning. |

The tracked `.env.example` contains placeholders, not usable credentials.
Never commit `.env` or replace placeholders with secrets in documentation.

Direct Python dependencies from `pyproject.toml`:

| Package | Requirement |
| --- | --- |
| Python | `>=3.13` |
| FastAPI | `>=0.165.2` |
| `httpx2` | `>=2.18.0` |
| MCP Python SDK (`mcp[cli]`) | `>=2.3.0` |
| OpenAI Python SDK | `>=3.65.0` |
| PyJWT | `>=2.15.1` |
| `python-dotenv` | `>=1.2.4` |
| Uvicorn | `>=0.55.0` |

`uv.lock` records the resolved Python dependency set. Node.js and the
filesystem MCP package are outside that Python lockfile.

## Startup and usage

### Insurance MCP on port 8080

Start the authenticated server in one PowerShell window:

```powershell
uv run python .\servers\insurance_server.py
```

Then run a client in another window:

```powershell
uv run python .\clients\insurance_client.py
uv run python .\clients\insurance_llm_client.py
```

The CLI clients use `INSURANCE_AUTH_URL` and `INSURANCE_MCP_URL`; configure
them for the local `/auth/login` and `/mcp` endpoints.

### WebMCP application on port 8000

Start FastAPI:

```powershell
uv run uvicorn servers.insurance_api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` in a WebMCP-capable browser, sign in, and submit
a query. The API serves the UI, static assets, REST operations, and authenticated
LLM orchestration on the same origin.

### GitHub and filesystem

Run remote GitHub clients after configuring their endpoint, token, and (for
the LLM client) OpenAI key:

```powershell
uv run python .\clients\github_client.py
uv run python .\clients\github_llm_client.py
```

Open the workspace in VS Code and start the `filesystem` MCP server from the
MCP controls for the local filesystem scenario.

## Regression coverage

### Eight local live regression scenarios

Use the running local MCP/API services and synthetic records to exercise these
end-to-end cases. This manual integration matrix is separate from the offline
unit-test count below and does not require live GitHub or OpenAI calls.

1. An active customer can log in and read their own policy status.
2. An active customer can read their own policy details, without premium or
   claim fields being substituted into that response.
3. An active customer can read claim status after ownership is resolved through
   the claim's associated policy.
4. An active customer can read premium details for their own policy.
5. A customer requesting another customer's policy, claim, or premium receives
   the same sanitized record-unavailable response as for a missing record.
6. A support agent discovers three permitted tools and can read permitted
   policy and claim information across customers.
7. A support-agent premium request has no permitted matching tool and must not
   select policy details as a substitute; direct premium execution remains
   denied by backend authorization. Check the WebMCP result and the MCP
   execution path separately.
8. Missing/invalid bearer authentication is rejected, and malformed record
   identifiers receive the documented client error.

### Offline tests

The current offline `unittest` suite contains 15 passing tests across
`tests/test_orchestration_core.py` and `tests/test_orchestration_adapters.py`.
It covers shared schema and argument validation, actual LLM exposure
diagnostics, no-tool results, customer/support role filtering, verified MCP
discovery, GitHub read-only filtering and multi-call behavior, Insurance
ownership/RBAC, and mocked WebMCP selection and API diagnostics.

Run it with:

```powershell
uv run python -m unittest discover -s tests -v
```

These are offline tests with mocked LLM responses; they do not prove live
OpenAI, GitHub, or native browser WebMCP availability.

## Tool-selection issues and resolutions

| Issue | Root cause | Resolution |
| --- | --- | --- |
| A support-agent premium request could lead the traditional MCP model to choose `get_policy_details`. | The client prompt listed all four operations, while MCP descriptions did not clearly distinguish policy details from premium and claim information. | Centralized precise descriptions, explicitly excluded premium/claim data from policy details, and shared direct-match/no-substitute instructions across both orchestrators. No keyword-based routing was added. |
| A support agent could be denied during WebMCP selection even when asking for an allowed operation. | The selector treated one known but role-restricted submitted tool as grounds to reject the whole definition list. | It now validates definitions, filters restricted tools using the verified server-side role before GPT-4o invocation, and continues to reject unknown names and invalid schemas. Execution authorization remains in place. |
| Browser-supplied results could appear authoritative. | The server receives the execution result from the browser and cannot independently attest that the browser executed the registered tool faithfully. | The result is treated as untrusted, generation is limited to successful results, failure/denial responses bypass the LLM, and the final answer includes a verification disclaimer. |

## Project structure

```text
MCPEngineering/
├── .env.example
├── .vscode/
│   └── mcp.json
├── clients/
│   ├── github_client.py
│   ├── github_llm_client.py
│   ├── insurance_client.py
│   └── insurance_llm_client.py
├── config/
│   └── role_permissions.json
├── data/
│   ├── claims.json
│   ├── credentials.json       # Synthetic password hashes/salts; no plaintext passwords
│   ├── customers.json
│   ├── policies.json
│   ├── premiums.json
│   └── support_agents.json
├── security/
│   ├── auth_middleware.py
│   ├── auth_routes.py
│   ├── auth_service.py
│   ├── authorization_service.py
│   ├── password_utils.py
│   ├── permission_service.py
│   ├── token_service.py
│   └── token_validator.py
├── servers/
│   ├── insurance_api.py        # FastAPI, REST, same-origin WebMCP app
│   └── insurance_server.py     # Authenticated MCP server, Streamable HTTP
├── services/
│   └── insurance_service.py    # Shared Insurance operations and record authorization
├── tests/
│   ├── test_orchestration_adapters.py
│   └── test_orchestration_core.py
├── utils/
│   ├── auth_client.py
│   ├── insurance_tool_descriptions.py
│   ├── llm_client.py
│   ├── logging_config.py
│   ├── mcp_connection.py
│   ├── mcp_orchestrator.py
│   ├── orchestration_core.py
│   ├── runtime_config.py
│   └── webmcp_orchestrator.py
├── web/
│   ├── app.js
│   ├── index.html
│   ├── insurance-tool-descriptions.json
│   ├── styles.css
│   ├── webmcp-orchestrator.js
│   └── webmcp-tools.js
├── pyproject.toml
└── uv.lock
```

## Known limitations and future work

- Native WebMCP APIs and browser support are experimental and may not be
  available in a user's browser.
- A browser-reported execution result is not independently verified by the
  server. The UI and final answer retain this limitation rather than presenting
  browser data as verified backend evidence.
- Traditional MCP console diagnostics report request and exposure details but
  do not explicitly confirm no-tool execution for the restricted-premium test.
- Semantic tool retrieval (for example, embedding-based search over a large
  tool catalog) is a future enhancement and is not implemented. Current
  selection is dynamic over the available, validated tools.
- JWT revocation/refresh, login rate limiting, centralized/tamper-resistant
  audit storage, and complete cross-process request correlation need production
  design.
- The GitHub MCP endpoint is external, and the filesystem package is launched
  through `npx` without a pinned package version.
- The Insurance API and MCP server bind to loopback HTTP by default; production
  deployment requires HTTPS and hardened infrastructure.
