export class WebMCPUnsupportedError extends Error {
  constructor() {
    super("Native WebMCP tools are not supported in this browser.");
    this.name = "WebMCPUnsupportedError";
  }
}

function createToolRequestError(message, category) {
  const error = new Error(message);
  error.webmcpCategory = category;
  return error;
}

async function loadToolDescriptions(signal) {
  const response = await fetch(
    "/assets/insurance-tool-descriptions.json",
    { signal },
  );
  if (!response.ok) {
    throw new Error("Insurance tool descriptions are unavailable.");
  }

  const descriptions = await response.json();
  const toolNames = [
    "get_policy_status",
    "get_policy_details",
    "get_claim_status",
    "get_premium_details",
  ];
  if (
    !descriptions ||
    typeof descriptions !== "object" ||
    toolNames.some(
      (name) =>
        typeof descriptions[name] !== "string" ||
        !descriptions[name].trim(),
    )
  ) {
    throw new Error("Insurance tool descriptions are invalid.");
  }
  return descriptions;
}

export async function registerInsuranceTools(accessToken) {
  const modelContext = document.modelContext;
  if (
    !modelContext ||
    typeof modelContext.registerTool !== "function" ||
    typeof modelContext.getTools !== "function"
  ) {
    throw new WebMCPUnsupportedError();
  }

  const registrationController = new AbortController();
  let active = true;
  const options = { signal: registrationController.signal };

  const executeRequest = async (endpoint, signal) => {
    if (!active) {
      throw createToolRequestError(
        "Sign in is required to use insurance tools.",
        "session_expired",
      );
    }

    let response;
    try {
      response = await fetch(endpoint, {
        headers: { Authorization: `Bearer ${accessToken}` },
        signal,
      });
    } catch {
      if (signal?.aborted) {
        throw createToolRequestError(
          "The insurance request was cancelled.",
          "cancelled",
        );
      }
      throw createToolRequestError(
        "The insurance service could not be reached.",
        "failed",
      );
    }

    if (!response.ok) {
      const failures = {
        400: {
          category: "failed",
          message: "The supplied identifier is invalid.",
        },
        401: {
          category: "session_expired",
          message: "Your session is invalid or has expired. Please sign in again.",
        },
        403: {
          category: "permission_denied",
          message: "You are not permitted to use this insurance tool.",
        },
        404: {
          category: "record_unavailable",
          message: "Record not found or access denied.",
        },
      };
      const failure = failures[response.status] ?? {
        category: "failed",
        message: "The insurance request could not be completed.",
      };
      throw createToolRequestError(failure.message, failure.category);
    }

    try {
      return await response.json();
    } catch {
      throw createToolRequestError(
        "The insurance service returned an invalid response.",
        "failed",
      );
    }
  };

  try {
    const descriptions = await loadToolDescriptions(
      registrationController.signal,
    );
    await document.modelContext.registerTool(
      {
        name: "get_policy_status",
        description: descriptions.get_policy_status,
        inputSchema: {
          type: "object",
          properties: {
            policy_id: {
              type: "string",
              description: "Policy identifier, for example POL1001.",
            },
          },
          required: ["policy_id"],
        },
        annotations: { readOnlyHint: true },
        execute: async ({ policy_id }, { signal } = {}) =>
          executeRequest(
            `/policies/${encodeURIComponent(policy_id)}/status`,
            signal,
          ),
      },
      options,
    );

    await document.modelContext.registerTool(
      {
        name: "get_policy_details",
        description: descriptions.get_policy_details,
        inputSchema: {
          type: "object",
          properties: {
            policy_id: {
              type: "string",
              description: "Policy identifier, for example POL1001.",
            },
          },
          required: ["policy_id"],
        },
        annotations: { readOnlyHint: true },
        execute: async ({ policy_id }, { signal } = {}) =>
          executeRequest(
            `/policies/${encodeURIComponent(policy_id)}`,
            signal,
          ),
      },
      options,
    );

    await document.modelContext.registerTool(
      {
        name: "get_claim_status",
        description: descriptions.get_claim_status,
        inputSchema: {
          type: "object",
          properties: {
            claim_id: {
              type: "string",
              description: "Claim identifier, for example CLM1001.",
            },
          },
          required: ["claim_id"],
        },
        annotations: { readOnlyHint: true },
        execute: async ({ claim_id }, { signal } = {}) =>
          executeRequest(
            `/claims/${encodeURIComponent(claim_id)}/status`,
            signal,
          ),
      },
      options,
    );

    await document.modelContext.registerTool(
      {
        name: "get_premium_details",
        description: descriptions.get_premium_details,
        inputSchema: {
          type: "object",
          properties: {
            policy_id: {
              type: "string",
              description: "Policy identifier, for example POL1001.",
            },
          },
          required: ["policy_id"],
        },
        annotations: { readOnlyHint: true },
        execute: async ({ policy_id }, { signal } = {}) =>
          executeRequest(
            `/policies/${encodeURIComponent(policy_id)}/premium`,
            signal,
          ),
      },
      options,
    );

    const discoveredTools = await document.modelContext.getTools();
    const discoveredNames = new Set(
      discoveredTools.map((tool) => tool.name),
    );
    if (
      ![
        "get_policy_status",
        "get_policy_details",
        "get_claim_status",
        "get_premium_details",
      ].every((name) => discoveredNames.has(name))
    ) {
      throw new Error("Registered insurance tools were not discoverable.");
    }
  } catch {
    active = false;
    registrationController.abort();
    throw new Error("Insurance tools could not be registered.");
  }

  return () => {
    if (!active) {
      return;
    }
    active = false;
    registrationController.abort();
  };
}
