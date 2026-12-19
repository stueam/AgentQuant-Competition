import { translate } from './i18n'
import type { components } from './api.generated'

export type Schema = components['schemas']
export type Catalog = Schema['Catalog']
export type Submission = Schema['Submission']
export type Run = Schema['Run']
export type Result = Schema['EvaluationResult']
export type Login = Schema['Login']
export type Register = Schema['Register']
export type Identity = Schema['Identity']
export type Team = Schema['Team']
export type Competition = Schema['CompetitionState']
export type Selection = Schema['Selection']
export type Upload = Schema['Upload']
export type Leaderboard = Schema['Leaderboard']
export type Assignment = Schema['Assignment']
type SettingsInput = Schema['CompetitionConfiguration']
export type CompetitionSettings = Omit<SettingsInput, 'max_worker_attempts'> &
  Partial<Pick<SettingsInput, 'max_worker_attempts'>>
export type ReplayMarket = Schema['ReplayMarket']
export const competitionPath = '/competitions/track-2'

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message)
  }
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`/api/v1${path}`, { cache: 'no-store', ...init })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    const fallback = response.status === 422 ? translate("请检查输入字段") : translate("请求失败（{0}），请重试", response.status)
    const message = typeof error?.message === 'string' ? error.message : fallback
    throw new ApiError(response.status, message, typeof error?.code === 'string' ? error.code : undefined)
  }
  return response
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  return response.json() as Promise<T>
}

function post(body?: object, csrf?: string, extraHeaders?: Record<string, string>, method = 'POST'): RequestInit {
  const headers = new Headers(extraHeaders)
  if (csrf) headers.set('X-CSRF-Token', csrf)
  if (body) headers.set('Content-Type', 'application/json')
  return { method, headers, body: body && JSON.stringify(body) }
}

function runPart<T>(id: string, part: string, signal: AbortSignal, authenticated: boolean) {
  return json<T>(`/runs/${encodeURIComponent(id)}/${part}`, {
    signal, credentials: validationCredentials(authenticated),
  })
}

function validationCredentials(authenticated: boolean): RequestCredentials {
  return authenticated ? 'same-origin' : 'omit'
}

export const api = {
  me: (signal: AbortSignal) => json<Identity>('/me', { signal }),
  login: (body: Login) => json<Identity>('/auth/login', post(body)),
  register: async (body: Register) => { await request('/auth/register', post(body)) },
  logout: async (csrf: string) => { await request('/auth/logout', post(undefined, csrf)) },
  team: (id: string, signal: AbortSignal) => json<Team>(`/teams/${encodeURIComponent(id)}`, { signal }),
  createTeam: (body: Schema['TeamCreate'], csrf: string) => json<Schema['CreatedTeam']>('/teams', post(body, csrf)),
  joinTeam: (body: Schema['JoinTeam'], csrf: string) => json<Team>('/teams/join', post(body, csrf)),
  datasets: (signal: AbortSignal) => json<Schema['CatalogEntry'][]>(competitionPath + '/datasets', { signal }),
  submission: (id: string, signal: AbortSignal, auth: boolean) => json<Submission>('/submissions/' + encodeURIComponent(id), { signal, credentials: validationCredentials(auth) }),
  smoke: (id: string, key: string, csrf: string) => json<Run>('/submissions/' + encodeURIComponent(id) + '/smoke-tests', post(undefined, csrf, { 'Idempotency-Key': key })),
  smokeStatus: (id: string, signal: AbortSignal) =>
    json<Schema['SmokeStatus']>(`/submissions/${encodeURIComponent(id)}/smoke-tests/latest`, { signal }),
  validationDatasets: (signal: AbortSignal) =>
    json<Catalog['datasets']>(`${competitionPath}/datasets?partition=validation`, { signal }),
  result: (id: string, signal: AbortSignal, auth: boolean) => runPart<Result>(id, 'result', signal, auth),
  replay: (id: string, signal: AbortSignal, auth: boolean) => runPart<ReplayMarket>(id, 'replay', signal, auth),
  officialReplay: (id: string, signal: AbortSignal) =>
    json<ReplayMarket>(`/admin/runs/${encodeURIComponent(id)}/replay`, { signal }),
  trace: async (id: string, auth: boolean, official: boolean) =>
    (await request(`${official ? '/admin' : ''}/runs/${encodeURIComponent(id)}/trace`, {
      credentials: validationCredentials(auth),
    })).blob(),
  downloadLink: (body: Schema['DatasetDownload'] | Schema['UploadDownload'] | Schema['AttachmentDownload'], csrf: string) =>
    json<Schema['DownloadLink']>('/download-links', post(body, csrf)),
  attempts: (id: string, signal: AbortSignal, auth: boolean) => runPart<Schema['RunAttempt'][]>(id, 'attempts', signal, auth),
  shortfalls: (id: string, offset: number, signal: AbortSignal, auth: boolean) =>
    runPart<Schema['OrderShortfall'][]>(id, 'order-shortfalls?limit=50&offset=' + offset, signal, auth),
  catalog: (signal: AbortSignal) => json<Catalog>('/catalog', { signal }),
  submissions: (signal: AbortSignal, authenticated: boolean, offset = 0, limit?: number) =>
    json<Submission[]>(limit === undefined ? '/submissions' : `/submissions?offset=${offset}&limit=${limit}`,
      { signal, credentials: validationCredentials(authenticated) }),
  submit: (body: Schema['CreateSubmission'], csrf?: string) =>
    json<Submission>('/submissions', { ...post(body, csrf), credentials: validationCredentials(Boolean(csrf)) }),
  start: (body: Schema['CreateRun'], key: string, csrf?: string) =>
    json<Run>('/runs', { ...post(body, csrf, { 'Idempotency-Key': key }), credentials: validationCredentials(Boolean(csrf)) }),
  run: (id: string, signal: AbortSignal, authenticated: boolean) =>
    json<Run>(`/runs/${encodeURIComponent(id)}`, { signal, credentials: validationCredentials(authenticated) }),
  metrics: (id: string, signal: AbortSignal, auth: boolean) => runPart<Schema['Metrics']>(id, 'metrics', signal, auth),
  equity: (id: string, signal: AbortSignal, auth: boolean) => runPart<Schema['EquityPoint'][]>(id, 'equity', signal, auth),
  trades: (id: string, offset: number, limit: number, signal: AbortSignal, auth: boolean) =>
    runPart<Schema['TradePage']>(id, `trades?offset=${offset}&limit=${limit}`, signal, auth),
  competition: (signal: AbortSignal) => json<Competition>(competitionPath, { signal }),
  selection: (signal: AbortSignal) => json<Selection>(`${competitionPath}/final-selection`, { signal }),
  choose: (body: Schema['SelectionInput'], csrf: string) =>
    json<Selection>(`${competitionPath}/final-selection`, post(body, csrf, undefined, 'PUT')),
  receipt: (signal: AbortSignal) => json<Schema['FreezeReceipt']>(`${competitionPath}/freeze-receipt`, { signal }),
  registerUpload: (body: Schema['UploadInput'], csrf: string) => json<Upload>('/uploads', post(body, csrf)),
  upload: (id: string) => json<Upload>(`/uploads/${encodeURIComponent(id)}`),
  putUpload: async (id: string, file: File, csrf: string) => {
    await request(`/uploads/${encodeURIComponent(id)}/content`, {
      method: 'PUT', body: file, headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/zip' },
    })
  },
  completeUpload: (id: string, key: string, csrf: string) =>
    json<Upload>(`/uploads/${encodeURIComponent(id)}/complete`, post(undefined, csrf, { 'Idempotency-Key': key })),
  transferCaptain: (team: string, member_id: string, csrf: string) =>
    json<Team>('/teams/' + encodeURIComponent(team) + '/captain', post({ member_id }, csrf, undefined, 'PUT')),
  attachReport: (file: File, csrf: string) => json<Schema['ReportAttachment']>('/report-attachments?' + new URLSearchParams({ name: file.name }), {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': csrf }, body: file,
  }),
  correctBatch: (body: Schema['CorrectionInput'], csrf: string) => json<Schema['OfficialBatch']>('/admin/official-runs/corrections', post(body, csrf)),
  publishedVersion: (id: string, signal?: AbortSignal) => json<Leaderboard>(competitionPath + '/leaderboards/' + encodeURIComponent(id), { signal }),
  evidence: (id: string, signal: AbortSignal) => json<Schema['LeaderboardEvidence']>('/admin/leaderboards/' + encodeURIComponent(id) + '/evidence', { signal }),
  operations: (signal: AbortSignal) => json<Schema['OperationsStatus']>('/admin/operations', { signal }),
  audit: (after: number, signal: AbortSignal) => json<Schema['AuditEvent'][]>('/admin/audit-events?limit=20&after_id=' + after, { signal }),
  invite: (role: Schema['RegistrationInvite']['role'], csrf: string) => json<Schema['IssuedInvite']>('/admin/invites', post({ role }, csrf)),
  configure: (body: CompetitionSettings, csrf: string) =>
    json<Competition>(`/admin${competitionPath}`, post(body, csrf, undefined, 'PUT')),
  completeOfficialCalendar: (body: Schema['OfficialCalendarInput'], csrf: string) =>
    json<Competition>(`/admin${competitionPath}/official-calendar`, post(body, csrf, undefined, 'PUT')),
  freeze: (csrf: string) => json<Schema['FreezeSummary']>(`/admin${competitionPath}/freeze`, post(undefined, csrf)),
  officialBatch: (id: string, signal?: AbortSignal) =>
    json<Schema['OfficialBatch']>(`/admin/official-runs/${encodeURIComponent(id)}`, { signal }),
  createOfficialBatch: (csrf: string) => json<Schema['OfficialBatch']>('/admin/official-runs', post(undefined, csrf)),
  retryOfficialRun: (id: string, reason: string, csrf: string) =>
    json<Schema['OfficialRun']>(`/admin/runs/${encodeURIComponent(id)}/retry`, post({ reason }, csrf)),
  officialResult: (id: string, signal: AbortSignal) =>
    json<Result>(`/admin/runs/${encodeURIComponent(id)}/result`, { signal }),
  excludeRun: (id: string, body: Schema['ExclusionInput'], csrf: string) =>
    json<Schema['ExclusionDecision']>(`/admin/runs/${encodeURIComponent(id)}/leaderboard-exclusion`, post(body, csrf, undefined, 'PUT')),
  leaderboard: (signal?: AbortSignal) => json<Leaderboard>(`${competitionPath}/leaderboard`, { signal }),
  previewLeaderboard: (csrf: string) => json<Leaderboard>('/admin/leaderboards', post(undefined, csrf)),
  publishLeaderboard: (id: string, csrf: string) =>
    json<Leaderboard>(`/admin/leaderboards/${encodeURIComponent(id)}/publish`, post(undefined, csrf)),
  reports: (admin: boolean, signal: AbortSignal) => json<Schema['Report'][]>(admin ? '/admin/reports' : '/reports', { signal }),
  submitReport: (body: Schema['ReportInput'], csrf: string) => json<Schema['Report']>('/reports', post(body, csrf)),
  assignReview: (body: Schema['AssignmentInput'], csrf: string) => json<Assignment>('/admin/review-assignments', post(body, csrf)),
  assignments: (signal: AbortSignal) => json<Assignment[]>('/reviews/assignments', { signal }),
  review: (id: string, body: Schema['ReviewInput'], csrf: string) =>
    json<Schema['Review']>(`/reviews/${encodeURIComponent(id)}`, post(body, csrf, undefined, 'PUT')),
}
