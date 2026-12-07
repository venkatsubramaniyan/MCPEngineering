"use strict";

import {
  registerInsuranceTools,
  WebMCPUnsupportedError,
} from "./webmcp-tools.js";
import {
  discoverTools,
  EmptyWebMCPToolsError,
  executeSelectedTool,
  WebMCPDiscoveryError,
  WebMCPExecutionError,
  WebMCPUnsupportedError as WebMCPDiscoveryUnsupportedError,
} from "./webmcp-orchestrator.js";

let accessToken = null;
let unregisterInsuranceTools = null;
let sessionVersion = 0;
let activeWorkflowController = null;
let submissionInProgress = false;

const loginSection = document.getElementById("login-section");
const chatSection = document.getElementById("chat-section");
const loginForm = document.getElementById("login-form");
const loginButton = document.getElementById("login-button");
const loginMessage = document.getElementById("login-message");
const queryForm = document.getElementById("query-form");
const queryInput = document.getElementById("query");
const queryButton = queryForm.querySelector('button[type="submit"]');
const responseArea = document.getElementById("response-area");

function renderWorkflow(
  answer,
  {
    discoveredCount = null,
    discoveredNames = null,
    llmRequestMade = null,
    llmToolCount = null,
    llmToolNames = null,
    selectedTool = null,
    selectedArguments = null,
    executionOutcome = "not started",
  } = {},
) {
  const answerParagraph = document.createElement("p");
  answerParagraph.textContent = answer;

  const diagnostics = document.createElement("pre");
  diagnostics.textContent = [
    `Discovered tools: ${discoveredCount ?? "unavailable"}`,
    `Discovered tool names: ${
      discoveredNames === null
        ? "unavailable"
        : discoveredNames.length === 0
          ? "none"
          : discoveredNames.join(", ")
    }`,
    `LLM request: ${
      llmRequestMade === true
        ? "made"
        : llmRequestMade === false
          ? "not made"
          : "unavailable"
    }`,
    `Tools exposed to LLM count: ${llmToolCount ?? "unavailable"}`,
    `Tools exposed to LLM names: ${
      llmToolNames === null
        ? "unavailable"
        : llmToolNames.length === 0
          ? "none"
          : llmToolNames.join(", ")
    }`,
    `Selected tool: ${selectedTool ?? "none"}`,
    `Arguments: ${
      selectedArguments === null
        ? "none"
        : JSON.stringify(selectedArguments, null, 2)
    }`,
    `Execution outcome: ${executionOutcome}`,
  ].join("\n");
  diagnostics.style.whiteSpace = "pre-wrap";
  diagnostics.style.overflowWrap = "anywhere";
  responseArea.replaceChildren(answerParagraph, diagnostics);
}

function getLlmDiagnostics(selection) {
  return {
    llmRequestMade:
      typeof selection.llm_request_made === "boolean"
        ? selection.llm_request_made
        : null,
    llmToolCount:
      Number.isSafeInteger(selection.llm_tool_count) &&
      selection.llm_tool_count >= 0
        ? selection.llm_tool_count
        : null,
    llmToolNames:
      Array.isArray(selection.llm_tool_names) &&
      selection.llm_tool_names.every((name) => typeof name === "string")
        ? selection.llm_tool_names
        : null,
  };
}

function isWorkflowCurrent(controller, version) {
  return (
    accessToken !== null &&
    sessionVersion === version &&
    activeWorkflowController === controller &&
    !controller.signal.aborted
  );
}

async function postAuthenticatedJson(path, payload, token, signal) {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok) {
    return { status: response.status, data: null };
  }

  try {
    return { status: response.status, data: await response.json() };
  } catch {
    return { status: 502, data: null };
  }
}

function showExpiredSession() {
  logout("Your session expired. Please sign in again.");
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginButton.disabled = true;
  loginMessage.textContent = "";

  const formData = new FormData(loginForm);
  try {
    const response = await fetch("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: formData.get("email"),
        password: formData.get("password"),
      }),
    });

    if (!response.ok) {
      loginMessage.textContent =
        response.status === 401
          ? "Invalid email or password."
          : "Unable to sign in right now. Please try again.";
      return;
    }

    const result = await response.json();
    if (
      typeof result.access_token !== "string" ||
      result.access_token.length === 0
    ) {
      loginMessage.textContent =
        "Unable to sign in right now. Please try again.";
      return;
    }

    accessToken = result.access_token;
    sessionVersion += 1;
    let toolsMessage = "Chat is not connected yet.";
    try {
      unregisterInsuranceTools = await registerInsuranceTools(accessToken);
      toolsMessage = "Native insurance tools are available to browser agents.";
    } catch (error) {
      toolsMessage =
        error instanceof WebMCPUnsupportedError
          ? "This browser does not support native WebMCP tools."
          : "Native insurance tools could not be registered.";
    }

    loginForm.reset();
    queryForm.reset();
    loginSection.hidden = true;
    chatSection.hidden = false;
    renderWorkflow(`${toolsMessage} Ask a question to start.`);
  } catch {
    loginMessage.textContent =
      "Unable to reach the sign-in service. Please try again.";
  } finally {
    loginButton.disabled = false;
  }
});

queryForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!accessToken || submissionInProgress) {
    return;
  }

  const query = queryInput.value.trim();
  if (!query) {
    renderWorkflow("Enter a question before submitting.");
    return;
  }

  const token = accessToken;
  const version = sessionVersion;
  const controller = new AbortController();
  activeWorkflowController = controller;
  submissionInProgress = true;
  queryButton.disabled = true;

  let discoveredCount = null;
  let discoveredNames = null;
  let llmDiagnostics = {
    llmRequestMade: null,
    llmToolCount: null,
    llmToolNames: null,
  };
  let selectedTool = null;
  let selectedArguments = null;

  try {
    renderWorkflow("Discovering native tools...", {
      executionOutcome: "discovery pending",
    });

    let discovery;
    try {
      discovery = await discoverTools();
    } catch (error) {
      if (!isWorkflowCurrent(controller, version)) {
        return;
      }

      const message =
        error instanceof WebMCPDiscoveryUnsupportedError
          ? "This browser does not support native WebMCP tools."
          : error instanceof EmptyWebMCPToolsError
            ? "No native tools are currently available."
            : error instanceof WebMCPDiscoveryError
              ? "Native tools could not be discovered."
              : "The workflow could not be started.";
      renderWorkflow(message, {
        discoveredCount: error instanceof EmptyWebMCPToolsError ? 0 : null,
        discoveredNames: error instanceof EmptyWebMCPToolsError ? [] : null,
        executionOutcome: "not started",
      });
      return;
    }

    if (!isWorkflowCurrent(controller, version)) {
      return;
    }

    const { openAITools, nativeToolsByName } = discovery;
    discoveredCount = openAITools.length;
    discoveredNames = openAITools.map(
      (tool) => tool.function.name,
    );
    renderWorkflow("Selecting a tool for your question...", {
      discoveredCount,
      discoveredNames,
      executionOutcome: "selection pending",
    });

    let selectionResponse;
    try {
      selectionResponse = await postAuthenticatedJson(
        "/agent/select-tool",
        { query, tools: openAITools },
        token,
        controller.signal,
      );
    } catch {
      if (isWorkflowCurrent(controller, version)) {
        renderWorkflow(
          "The tool-selection service could not be reached. Please try again.",
          {
            discoveredCount,
            discoveredNames,
            executionOutcome: "selection failed",
          },
        );
      }
      return;
    }

    if (!isWorkflowCurrent(controller, version)) {
      return;
    }
    if (selectionResponse.status === 401) {
      showExpiredSession();
      return;
    }
    if (selectionResponse.status === 403) {
      renderWorkflow("Access to the available tools is not permitted.", {
        discoveredCount,
        discoveredNames,
        executionOutcome: "denied",
      });
      return;
    }
    if (selectionResponse.status !== 200 || !selectionResponse.data) {
      renderWorkflow(
        selectionResponse.status === 400
          ? "The tool-selection request was invalid."
          : "Tool selection is temporarily unavailable. Please try again.",
        {
          discoveredCount,
          discoveredNames,
          executionOutcome: "selection failed",
        },
      );
      return;
    }

    const selection = selectionResponse.data;
    llmDiagnostics = getLlmDiagnostics(selection);
    if (selection.tool_required === false) {
      renderWorkflow(
        "No suitable permitted tool is available for this request. No business information was retrieved or generated.",
        {
          discoveredCount,
          discoveredNames,
          ...llmDiagnostics,
          executionOutcome: "no suitable tool",
        },
      );
      return;
    }
    if (
      selection.tool_required !== true ||
      typeof selection.tool_name !== "string" ||
      selection.arguments === null ||
      typeof selection.arguments !== "object" ||
      Array.isArray(selection.arguments)
    ) {
      renderWorkflow("Tool selection returned an invalid response.", {
        discoveredCount,
        discoveredNames,
        ...llmDiagnostics,
        executionOutcome: "selection failed",
      });
      return;
    }

    selectedTool = selection.tool_name;
    selectedArguments = selection.arguments;
    renderWorkflow("Executing the selected native tool...", {
      discoveredCount,
      discoveredNames,
      ...llmDiagnostics,
      selectedTool,
      selectedArguments,
      executionOutcome: "in progress",
    });

    let executionStatus;
    let executionResult;
    try {
      executionResult = await executeSelectedTool(
        selectedTool,
        selectedArguments,
        nativeToolsByName,
        controller.signal,
      );
      if (!isWorkflowCurrent(controller, version)) {
        return;
      }
      executionStatus =
        executionResult === null || executionResult === undefined
          ? "failed"
          : "success";
    } catch (error) {
      if (!isWorkflowCurrent(controller, version)) {
        return;
      }
      if (
        error instanceof WebMCPExecutionError &&
        error.category === "session_expired"
      ) {
        showExpiredSession();
        return;
      }

      executionStatus =
        error instanceof WebMCPExecutionError &&
        ["permission_denied", "record_unavailable"].includes(error.category)
          ? "denied"
          : "failed";
    }

    renderWorkflow(
      executionStatus === "success"
        ? "Generating the final answer..."
        : "Reporting the tool execution outcome...",
      {
        discoveredCount,
        discoveredNames,
        ...llmDiagnostics,
        selectedTool,
        selectedArguments,
        executionOutcome: executionStatus,
      },
    );

    const answerPayload = {
      query,
      tool_name: selectedTool,
      arguments: selectedArguments,
      execution_status: executionStatus,
    };
    if (executionStatus === "success") {
      answerPayload.execution_result = executionResult;
    }

    let answerResponse;
    try {
      answerResponse = await postAuthenticatedJson(
        "/agent/generate-answer",
        answerPayload,
        token,
        controller.signal,
      );
    } catch {
      if (isWorkflowCurrent(controller, version)) {
        renderWorkflow(
          "The answer service could not be reached. Please try again.",
          {
            discoveredCount,
            discoveredNames,
            ...llmDiagnostics,
            selectedTool,
            selectedArguments,
            executionOutcome: executionStatus,
          },
        );
      }
      return;
    }

    if (!isWorkflowCurrent(controller, version)) {
      return;
    }
    if (answerResponse.status === 401) {
      showExpiredSession();
      return;
    }
    if (answerResponse.status === 403) {
      renderWorkflow("The selected tool is not permitted.", {
        discoveredCount,
        discoveredNames,
        ...llmDiagnostics,
        selectedTool,
        selectedArguments,
        executionOutcome: "denied",
      });
      return;
    }
    if (
      answerResponse.status !== 200 ||
      typeof answerResponse.data?.answer !== "string"
    ) {
      renderWorkflow(
        answerResponse.status === 400
          ? "The final-answer request was invalid."
          : "A final answer could not be generated. Please try again.",
        {
          discoveredCount,
          discoveredNames,
          ...llmDiagnostics,
          selectedTool,
          selectedArguments,
          executionOutcome: executionStatus,
        },
      );
      return;
    }

    renderWorkflow(answerResponse.data.answer, {
      discoveredCount,
      discoveredNames,
      ...llmDiagnostics,
      selectedTool,
      selectedArguments,
      executionOutcome: executionStatus,
    });
  } catch {
    if (isWorkflowCurrent(controller, version)) {
      renderWorkflow("The request could not be completed. Please try again.", {
        discoveredCount,
        discoveredNames,
        ...llmDiagnostics,
        selectedTool,
        selectedArguments,
        executionOutcome: "failed",
      });
    }
  } finally {
    if (activeWorkflowController === controller) {
      activeWorkflowController = null;
      submissionInProgress = false;
      queryButton.disabled = false;
    }
  }
});

function logout(loginNotice = "") {
  sessionVersion += 1;
  activeWorkflowController?.abort();
  activeWorkflowController = null;
  submissionInProgress = false;
  queryButton.disabled = false;
  unregisterInsuranceTools?.();
  unregisterInsuranceTools = null;
  accessToken = null;
  queryForm.reset();
  responseArea.textContent = "";
  loginMessage.textContent = "";
  chatSection.hidden = true;
  loginSection.hidden = false;
  loginMessage.textContent = loginNotice;
  document.getElementById("email").focus();
}

document.getElementById("logout-button").addEventListener("click", () => logout());
