function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export class WebMCPUnsupportedError extends Error {
  constructor() {
    super("Native WebMCP tool discovery is not supported in this browser.");
    this.name = "WebMCPUnsupportedError";
  }
}

export class EmptyWebMCPToolsError extends Error {
  constructor() {
    super("No native WebMCP tools are available.");
    this.name = "EmptyWebMCPToolsError";
  }
}

export class WebMCPDiscoveryError extends Error {
  constructor(message) {
    super(message);
    this.name = "WebMCPDiscoveryError";
  }
}

export class WebMCPExecutionUnsupportedError extends Error {
  constructor() {
    super("Native WebMCP tool execution is not supported in this browser.");
    this.name = "WebMCPExecutionUnsupportedError";
  }
}

export class WebMCPUnknownToolError extends Error {
  constructor() {
    super("The selected native WebMCP tool is not available.");
    this.name = "WebMCPUnknownToolError";
  }
}

export class WebMCPInvalidArgumentsError extends Error {
  constructor() {
    super("The selected tool arguments are invalid.");
    this.name = "WebMCPInvalidArgumentsError";
  }
}

export class WebMCPExecutionError extends Error {
  constructor(category = "failed") {
    const messages = {
      session_expired: "Your session has expired. Please sign in again.",
      permission_denied: "You are not permitted to use this tool.",
      record_unavailable: "Record not found or access denied.",
      cancelled: "Tool execution was cancelled.",
      failed: "The selected native WebMCP tool could not be executed.",
    };
    const safeCategory = Object.hasOwn(messages, category)
      ? category
      : "failed";
    super(messages[safeCategory]);
    this.name = "WebMCPExecutionError";
    this.category = safeCategory;
  }
}

function executionErrorCategory(error, signal) {
  if (signal?.aborted || error?.name === "AbortError") {
    return "cancelled";
  }

  const category = error?.webmcpCategory;
  return [
    "session_expired",
    "permission_denied",
    "record_unavailable",
    "cancelled",
  ].includes(category)
    ? category
    : "failed";
}

export async function discoverTools() {
  const modelContext = globalThis.document?.modelContext;
  if (!modelContext || typeof modelContext.getTools !== "function") {
    throw new WebMCPUnsupportedError();
  }

  let nativeTools;
  try {
    nativeTools = await document.modelContext.getTools();
  } catch {
    throw new WebMCPDiscoveryError("Native WebMCP tools could not be discovered.");
  }

  if (!Array.isArray(nativeTools)) {
    throw new WebMCPDiscoveryError("Native WebMCP returned an invalid tool list.");
  }
  if (nativeTools.length === 0) {
    throw new EmptyWebMCPToolsError();
  }

  const openAITools = [];
  const nativeToolsByName = new Map();

  for (const nativeTool of nativeTools) {
    if (
      !isObject(nativeTool) ||
      typeof nativeTool.name !== "string" ||
      !nativeTool.name.trim() ||
      typeof nativeTool.description !== "string" ||
      !nativeTool.description.trim() ||
      !isObject(nativeTool.inputSchema) ||
      nativeTool.inputSchema.type !== "object"
    ) {
      throw new WebMCPDiscoveryError(
        "A native WebMCP tool has an invalid definition.",
      );
    }

    if (nativeToolsByName.has(nativeTool.name)) {
      throw new WebMCPDiscoveryError(
        "Native WebMCP returned duplicate tool names.",
      );
    }

    let parameters;
    try {
      parameters = JSON.parse(JSON.stringify(nativeTool.inputSchema));
    } catch {
      throw new WebMCPDiscoveryError(
        "A native WebMCP tool schema could not be converted.",
      );
    }

    nativeToolsByName.set(nativeTool.name, nativeTool);
    openAITools.push({
      type: "function",
      function: {
        name: nativeTool.name,
        description: nativeTool.description,
        parameters,
      },
    });
  }

  return { openAITools, nativeToolsByName };
}

export async function executeSelectedTool(
  selectedToolName,
  validatedArguments,
  nativeToolsByName,
  signal,
) {
  if (
    typeof selectedToolName !== "string" ||
    !selectedToolName.trim() ||
    !(nativeToolsByName instanceof Map)
  ) {
    throw new WebMCPUnknownToolError();
  }

  const discoveredTool = nativeToolsByName.get(selectedToolName);
  if (!isObject(discoveredTool) || discoveredTool.name !== selectedToolName) {
    throw new WebMCPUnknownToolError();
  }

  if (!isObject(validatedArguments)) {
    throw new WebMCPInvalidArgumentsError();
  }

  let toolArguments;
  try {
    const serializedArguments = JSON.stringify(validatedArguments);
    if (typeof serializedArguments !== "string") {
      throw new TypeError();
    }
    toolArguments = JSON.parse(serializedArguments);
    if (!isObject(toolArguments)) {
      throw new TypeError();
    }
  } catch {
    throw new WebMCPInvalidArgumentsError();
  }

  const modelContext = globalThis.document?.modelContext;
  if (
    !modelContext ||
    typeof modelContext.getTools !== "function" ||
    typeof modelContext.executeTool !== "function"
  ) {
    throw new WebMCPExecutionUnsupportedError();
  }
  if (signal?.aborted) {
    throw new WebMCPExecutionError("cancelled");
  }

  let registeredTools;
  try {
    registeredTools = await modelContext.getTools();
  } catch (error) {
    throw new WebMCPExecutionError(executionErrorCategory(error, signal));
  }

  if (!Array.isArray(registeredTools)) {
    throw new WebMCPExecutionError();
  }

  const matchingTools = registeredTools.filter(
    (tool) => isObject(tool) && tool.name === selectedToolName,
  );
  if (matchingTools.length !== 1) {
    throw new WebMCPUnknownToolError();
  }

  try {
    if (signal) {
      return await modelContext.executeTool(
        matchingTools[0],
        toolArguments,
        { signal },
      );
    }
    return await modelContext.executeTool(matchingTools[0], toolArguments);
  } catch (error) {
    throw new WebMCPExecutionError(executionErrorCategory(error, signal));
  }
}
