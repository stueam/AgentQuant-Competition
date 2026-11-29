import type { components } from "./api.generated";

type Schema = components["schemas"];
export type Catalog = Schema["Catalog"];
export type Submission = Schema["Submission"];
export type Run = Schema["Run"];
export type Result = Schema["EvaluationResult"];
export type Competition = Schema["Competition"];
export type Team = Schema["Team"];
export type Batch = Schema["Batch"];
export type BatchEntry = Schema["BatchEntry"];
export type StrategyParameters = Schema["StrategyParameters"];
export type Schedule = Schema["Schedule"];
export type ReplayMarket = Schema["ReplayMarket"];
let viewer: { role: "organizer" | "player"; teamId: string } = {
  role: "organizer",
  teamId: "",
};

function viewerHeaders(): Record<string, string> {
  const token =
    viewer.role === "player"
      ? sessionStorage.getItem("agentquant-player-access")
      : null;
  return token
    ? { "X-Demo-Access": token }
    : {
        "X-Demo-Role": viewer.role,
        ...(viewer.teamId ? { "X-Demo-Team": viewer.teamId } : {}),
      };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: {
      ...init?.headers,
      ...viewerHeaders(),
    },
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(
      error?.message ??
        (response.status === 422 ? "请检查输入字段" : "请求失败，请重试"),
    );
  }
  return response.json() as Promise<T>;
}

function post(body: object, headers?: Record<string, string>): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  };
}

export const api = {
  mode: (mode: "debug" | "final") =>
    request<Competition>("/competition/mode", {
      ...post({ mode }),
      method: "PUT",
    }),
  playerAccess: (teamId: string) =>
    request<Schema["PlayerAccess"]>(
      "/demo/player-access",
      post({ team_id: teamId }),
    ),
  setViewer: (role: "organizer" | "player", teamId: string) => {
    viewer = { role, teamId };
  },
  evaluate: (submissionId: string | undefined, key: string) =>
    request<Schema["EvaluateResponse"]>(
      "/competition/evaluate",
      post({ submission_id: submissionId }, { "Idempotency-Key": key }),
    ),
  schedule: (body: Schedule) =>
    request<Competition>("/competition/schedule", {
      ...post(body),
      method: "PUT",
    }),
  finalize: () => request<Competition>("/competition/finalize", post({})),
  trace: async (runId: string) => {
    const response = await fetch(`/api/v1/runs/${runId}/trace`, {
      headers: viewerHeaders(),
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.message);
    }
    return response.text();
  },
  competition: () => request<Competition>("/competition"),
  seed: () => request<Competition>("/competition/demo", post({})),
  team: (name: string) => request<Team>("/teams", post({ name })),
  select: (teamId: string, submissionId: string) =>
    request<Competition>(`/teams/${teamId}/final-selection`, {
      ...post({ submission_id: submissionId }),
      method: "PUT",
    }),
  test: (key: string) =>
    request<Competition>(
      "/competition/batches",
      post({}, { "Idempotency-Key": key }),
    ),
  publish: (batchId: string) =>
    request<Competition>(`/competition/batches/${batchId}/publish`, post({})),
  reopen: () => request<Competition>("/competition/reopen", post({})),
  catalog: () => request<Catalog>("/catalog"),
  submissions: () => request<Submission[]>("/submissions"),
  submit: (body: Schema["CreateSubmission"]) =>
    request<Submission>("/submissions", post(body)),
  start: (body: Schema["CreateRun"], key: string) =>
    request<Run>("/runs", post(body, { "Idempotency-Key": key })),
  run: (id: string) => request<Run>(`/runs/${id}`),
  result: (id: string) => request<Result>(`/runs/${id}/result`),
  replay: (id: string) => request<ReplayMarket>(`/runs/${id}/replay`),
};
