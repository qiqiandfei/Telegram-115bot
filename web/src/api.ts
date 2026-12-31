const API_PREFIX = '/api'

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_PREFIX}${path}`, {
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      ...init?.headers,
    },
    ...init,
  })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(payload.detail ?? `请求失败 (${response.status})`, response.status)
  }
  return payload as T
}

export interface Session {
  authenticated: boolean
  username?: string | null
  version?: string
}

export interface StatusCount {
  time: string
  total: number
  completed: number
  pending: number
  manual: number
  ignored: number
  unsubmitted: number
}

export interface DirectorySummary {
  path: string
  total: number
  completed: number
  pending: number
  manual: number
  ignored: number
  unsubmitted: number
}

export interface DashboardSummary {
  range_days: number
  bucket: 'day' | 'week' | 'month'
  generated_at: string
  totals: {
    resources: number
    completed: number
    pending: number
    manual: number
    ignored: number
    unsubmitted: number
    completion_rate: number
    directories: number
  }
  time_series: StatusCount[]
  directories: DirectorySummary[]
  directory_time_series: Array<{ path: string; time: string; total: number }>
  recent: Array<{
    title: string
    path: string
    status: string
    source: string
    created_at: string | null
  }>
}

export interface TaskList {
  items: Array<{
    magnet: string
    title: string
    save_path: string | null
    retry_count: number
    max_submit_attempts: number
    retry_state:
      | 'completed'
      | 'manual'
      | 'ignored'
      | 'archived'
      | 'cooldown'
      | 'waiting_retry'
      | 'retry_exhausted'
      | 'processing'
    last_status: number | null
    needs_manual: number
    next_retry_at: string | null
    last_seen_at: string | null
    completed_at: string | null
    archived_at?: string | null
    created_at: string
    source_url?: string | null
    source_detail?: {
      source?: string
      poster_url?: string | null
      local_poster_path?: string | null
      publish_date?: string | null
      category?: string | null
      number?: string | null
      movie_type?: string | null
      size?: string | null
      actress?: string | null
      description?: string | null
    } | null
  }>
  total: number
  page: number
  page_size: number
}

export interface Subscription {
  id: string
  name: string
  enabled: boolean
  schedule: string
  path: string
  records: number
  completed: number
}

export interface Operation {
  id: string
  source_id: string
  state: 'running' | 'completed' | 'failed'
  message: string
  created_at: string
  updated_at: string
}

export interface StrmSyncDirectory {
  category: string
  name: string
  path: string
}

export interface StrmSyncJob {
  id: string
  username: string
  source: 'web' | 'telegram'
  directory: string
  mode: 'incremental' | 'rebuild'
  state:
    | 'queued'
    | 'running'
    | 'cancellation_requested'
    | 'completed'
    | 'completed_with_errors'
    | 'cancelled'
    | 'failed'
  phase: string
  message: string
  total_files: number
  processed_files: number
  created_files: number
  updated_files: number
  deleted_files: number
  failed_files: number
  request_count: number
  detail: Array<{ path: string; error: string }>
  created_at: string
  updated_at: string
  finished_at: string | null
}

export interface AuditItem {
  id: number
  username: string
  action: string
  target: string
  result: string
  detail: Record<string, unknown>
  created_at: string
}

export interface SehuaDataItem {
  id: number
  section_name: string | null
  av_number: string | null
  title: string | null
  movie_type: string | null
  size: string | null
  magnet: string | null
  post_url: string | null
  publish_date: string | null
  pub_url: string | null
  save_path: string | null
  is_download: number
  created_at: string
}

export interface SehuaDataList {
  items: SehuaDataItem[]
  next_cursor: number | null
  has_more: boolean
  total: number
  page: number
}

export interface SehuaFilters {
  section_name: string
  movie_type: string
  title: string
  date_from: string
  date_to: string
}

export interface Health {
  started_at: string
  checked_at: string
  checks: Array<{
    name: string
    status: 'healthy' | 'configured' | 'disabled' | 'unavailable'
    detail: string
  }>
}

export interface ConfigField {
  path: string
  label: string
  control:
    | 'text'
    | 'path'
    | 'password'
    | 'number'
    | 'switch'
    | 'select'
    | 'strm-mode'
    | 'time'
    | 'cron'
    | 'path-list'
    | 'category-list'
  options: string[] | null
  value: unknown
  sensitive: boolean
  restart_required: boolean
  secret_configured?: boolean
  description: string
  columns?: Array<{
    key: string
    label: string
    type?: string
    true?: string
    false?: string
    description?: string
    width?: string
    options?: string[]
  }>
}

export interface ConfigSection {
  title: string
  description: string
  fields: ConfigField[]
}

export interface ConfigGroup {
  id: string
  title: string
  description: string
  icon: string
  sections: ConfigSection[]
}

export interface ConfigSchema {
  groups: ConfigGroup[]
  config_path: string
  backup_suffix: string
  strategy_path: string
}

export interface ConfigPreview {
  changes: Record<
    string,
    { before: unknown; after: unknown; restart_required: boolean }
  >
  ignored_secrets: string[]
  diff?: string
  saved?: boolean
  restart_required?: boolean
  backup_path?: string
  final_yaml?: string
  changed_lines?: number[]
  secrets_redacted?: boolean
  final_strategy_yaml?: string
  strategy_changed?: boolean
  strategy_path?: string
  strategy_backup_path?: string | null
}

export interface TelegramSessionFlow {
  request_id: string
  state: 'awaiting_code' | 'awaiting_password' | 'completed'
  phone_masked: string
  expires_at: string
  account?: {
    first_name: string
    username: string
    phone: string
  }
}

export interface TelegramSessionStatus {
  configured: boolean
  session_exists: boolean
  session_size: number | null
  session_updated_at: string | null
  active_flow: TelegramSessionFlow | null
  busy: boolean
  validation: TelegramSessionValidation
  validation_in_progress: boolean
}

export interface TelegramSessionValidation {
  state: 'unchecked' | 'missing' | 'valid' | 'invalid' | 'error'
  checked_at: string | null
  account: {
    first_name: string
    username: string
  } | null
  detail: string | null
  session_updated_at?: string | null
}

export function getSession() {
  return request<Session>('/auth/session')
}

export function login(username: string, password: string) {
  return request<Session>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function logout() {
  return request<Session>('/auth/logout', { method: 'POST' })
}

export interface Cloud115Overview {
  available: boolean
  user_name: string
  vip_level: string
  vip_expire: string
  quota: {
    used: number
    total: number
    remaining: number
    percent: number
  } | null
  space: {
    used_format: string
    total_format: string
    remain_format: string
    percent: number
  } | null
  fetched_at: string
  error: string | null
}

export function getDashboard(days: number, bucket: 'day' | 'week' | 'month') {
  return request<DashboardSummary>(`/dashboard/summary?days=${days}&bucket=${bucket}`)
}

export function get115Overview(refresh = false) {
  return request<Cloud115Overview>(
    `/dashboard/115-overview?refresh=${refresh ? 'true' : 'false'}&t=${Date.now()}`,
  )
}

export interface Update115TokenResponse {
  ok: boolean
  verified: boolean
  user_name: string
  message: string
}

export function update115Token(access_token: string, refresh_token: string, verify = true) {
  return request<Update115TokenResponse>('/dashboard/115-token', {
    method: 'POST',
    body: JSON.stringify({ access_token, refresh_token, verify }),
  })
}

export function getTasks(
  page: number,
  pageSize: number,
  status: 'all' | 'pending' | 'manual' | 'ignored' | 'archived',
  keyword = '',
) {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    status,
    keyword,
  })
  return request<TaskList>(`/tasks?${params}`)
}

export function getTaskDetail(magnet: string) {
  return request<TaskList['items'][number]>(`/tasks/detail?magnet=${encodeURIComponent(magnet)}`)
}

function sehuaFilterParams(filters: SehuaFilters) {
  const params = new URLSearchParams()
  if (filters.section_name) params.set('section_name', filters.section_name)
  if (filters.movie_type) params.set('movie_type', filters.movie_type)
  if (filters.title) params.set('title', filters.title)
  if (filters.date_from) params.set('date_from', filters.date_from)
  if (filters.date_to) params.set('date_to', filters.date_to)
  return params
}

export function getSehuaFilterOptions() {
  return request<{ sections: string[]; movie_types: string[] }>('/sehua-data/filters')
}

export function getSehuaData(
  pageSize: number,
  page: number,
  cursor: number | null,
  filters: SehuaFilters,
) {
  const params = sehuaFilterParams(filters)
  params.set('page_size', String(pageSize))
  params.set('page', String(page))
  if (cursor) params.set('cursor', String(cursor))
  return request<SehuaDataList>(`/sehua-data?${params}`)
}

export function sehuaExportUrl(filters: SehuaFilters) {
  const params = sehuaFilterParams(filters)
  return `/api/sehua-data/export?${params}`
}

export function sendSehuaExportToTelegram(filters: SehuaFilters) {
  return request<{ sent: boolean; filename: string; size: number }>(
    '/sehua-data/export/telegram',
    {
      method: 'POST',
      body: JSON.stringify(filters),
    },
  )
}


export function getSubscriptions() {
  return request<{ items: Subscription[] }>('/subscriptions')
}

export interface LogAlertItem {
  level: 'CRITICAL' | 'ERROR' | 'WARNING'
  module: string
  count: number
  last_seen: string
  sample: string
  keyword: string
}

export interface LogAlertsResponse {
  hours: number
  error_count: number
  warning_count: number
  total_count: number
  items: LogAlertItem[]
}

export interface StrategyRuleEvaluation {
  index: number
  strategy_name: string
  section_name: string
  pattern: string
  require_heat: boolean
  require_reward: boolean
  specify_save_path: string
  pattern_matched: boolean
  heat_ok: boolean
  reward_ok: boolean
  matched: boolean
  error: string | null
}

export interface StrategyTestResult {
  allowed: boolean
  reason: string
  matched_rule: StrategyRuleEvaluation | null
  save_path: string
  section_rule_count: number
  evaluations: StrategyRuleEvaluation[]
}

export function getHealth() {
  return request<Health>('/health')
}

export function getLogs(
  level: string,
  limit: number,
  keyword = '',
  module = 'all',
) {
  const params = new URLSearchParams({
    level,
    limit: String(limit),
    module,
    t: String(Date.now()),
  })
  if (keyword.trim()) params.set('keyword', keyword.trim())
  return request<{
    lines: string[]
    path: string
    modified_at: string | null
    size: number
    total_matched?: number
  }>(`/logs?${params}`)
}

export function getLogAlerts(hours = 24, limit = 12) {
  return request<LogAlertsResponse>(
    `/logs/alerts?hours=${hours}&limit=${limit}&t=${Date.now()}`,
  )
}

export function testStrategyRules(payload: {
  section_name: string
  title: string
  has_heat: boolean
  has_reward: boolean
  rules?: Array<Record<string, unknown>>
}) {
  return request<StrategyTestResult>('/config/strategy/test', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function applyTaskAction(
  action: 'retry' | 'ignore' | 'archive',
  magnets: string[] | null,
) {
  return request<{ action: string; affected: number }>('/tasks/actions', {
    method: 'POST',
    body: JSON.stringify({ action, magnets }),
  })
}

export function runSubscription(sourceId: string) {
  return request<Operation>(`/subscriptions/${sourceId}/run`, { method: 'POST' })
}

export function getOperations() {
  return request<{ items: Operation[] }>('/operations')
}

export function getStrmSyncDirectories() {
  return request<{ items: StrmSyncDirectory[]; strm_mode: string }>(
    '/strm-sync/directories',
  )
}

export function getStrmSyncJobs() {
  return request<{ items: StrmSyncJob[] }>('/strm-sync/jobs')
}

export function startStrmSync(
  directory: string,
  mode: 'incremental' | 'rebuild',
) {
  return request<StrmSyncJob>('/strm-sync/jobs', {
    method: 'POST',
    body: JSON.stringify({ directory, mode }),
  })
}

export function cancelStrmSync(jobId: string) {
  return request<StrmSyncJob>(`/strm-sync/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  })
}

export function getAuditLogs(limit = 100) {
  return request<{ items: AuditItem[] }>(`/audit?limit=${limit}`)
}

export function taskImageUrl(path: string) {
  return `/api/task-image?path=${encodeURIComponent(path)}`
}

export function getConfig() {
  return request<ConfigSchema>('/config')
}

export function previewConfig(changes: Record<string, unknown>) {
  return request<ConfigPreview>('/config/preview', {
    method: 'POST',
    body: JSON.stringify({ changes }),
  })
}

export function saveConfig(changes: Record<string, unknown>) {
  return request<ConfigPreview>('/config/save', {
    method: 'POST',
    body: JSON.stringify({ changes }),
  })
}

export function getTelegramSessionStatus() {
  return request<TelegramSessionStatus>('/telegram-session')
}

export function startTelegramSession(phone: string, replace: boolean) {
  return request<TelegramSessionFlow>('/telegram-session/start', {
    method: 'POST',
    body: JSON.stringify({ phone, replace }),
  })
}

export function checkTelegramSession() {
  return request<TelegramSessionValidation>('/telegram-session/check', {
    method: 'POST',
  })
}

export function submitTelegramCode(requestId: string, code: string) {
  return request<TelegramSessionFlow>('/telegram-session/code', {
    method: 'POST',
    body: JSON.stringify({ request_id: requestId, secret: code }),
  })
}

export function submitTelegramPassword(requestId: string, password: string) {
  return request<TelegramSessionFlow>('/telegram-session/password', {
    method: 'POST',
    body: JSON.stringify({ request_id: requestId, secret: password }),
  })
}

export function cancelTelegramSession(requestId: string) {
  return request<{ cancelled: boolean }>('/telegram-session/cancel', {
    method: 'POST',
    body: JSON.stringify({ request_id: requestId }),
  })
}

export interface MediaVaultItem {
  id: number
  media_id: number
  source_type: string
  download_url: string
  url_hash: string
  season: number | null
  episode_label: string
  quality: string
  size: string
  file_name: string
  save_path: string
  downloaded_at: string
}

export interface MediaVaultEntry {
  id: number
  media_type: 'movie' | 'series'
  tmdb_id: number | null
  title: string
  original_title: string
  year: string
  release_date: string
  country: string
  actors: string
  genres: string
  category_name: string
  save_path: string
  poster_url: string
  rating: number
  overview: string
  note: string
  source: string
  item_count: number
  last_downloaded_at: string
  created_at: string
  items: MediaVaultItem[]
}

export interface QuickOfflineCategory {
  group: string
  name: string
  path: string
  media_type: 'movie' | 'series'
}

export interface SeriesPlanFile {
  source_name: string
  episode: string
  target_name: string
}

export interface SeriesPendingReview {
  task_id: string
  resource_name: string
  source_path: string
  save_path: string
  link: string
  series_name: string
  season: number
  files: SeriesPlanFile[]
}

export function getMediaVaultFilters() {
  return request<{ categories: string[]; years: string[] }>('/media-vault/filters')
}

export function getMediaVault(params: {
  page: number
  page_size: number
  media_type: 'all' | 'movie' | 'series'
  category_name?: string
  year?: string
  keyword?: string
}) {
  const query = new URLSearchParams({
    page: String(params.page),
    page_size: String(params.page_size),
    media_type: params.media_type,
  })
  if (params.category_name) query.set('category_name', params.category_name)
  if (params.year) query.set('year', params.year)
  if (params.keyword?.trim()) query.set('keyword', params.keyword.trim())
  return request<{
    items: MediaVaultEntry[]
    total: number
    page: number
    page_size: number
  }>(`/media-vault?${query}`)
}

export function createMediaVaultItem(payload: {
  media_type: 'movie' | 'series'
  title: string
  download_url: string
  save_path?: string
  category_name?: string
  year?: string
  season?: number | null
  episode_label?: string
  quality?: string
  size?: string
}) {
  return request<{ media_id: number }>('/media-vault/items', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateMediaVaultNote(mediaId: number, note: string) {
  return request<{ updated: boolean }>(`/media-vault/${mediaId}/note`, {
    method: 'PATCH',
    body: JSON.stringify({ note }),
  })
}

export function refreshMediaVaultTmdb(mediaId: number) {
  return request<MediaVaultEntry>(`/media-vault/${mediaId}/refresh-tmdb`, {
    method: 'POST',
  })
}

export function deleteMediaVaultEntry(mediaId: number) {
  return request<{ deleted: boolean }>(`/media-vault/${mediaId}`, {
    method: 'DELETE',
  })
}

export function deleteMediaVaultItem(itemId: number) {
  return request<{ deleted: boolean }>(`/media-vault/items/${itemId}`, {
    method: 'DELETE',
  })
}

export function getMediaShareText(mediaIds: number[]) {
  return request<{ text: string }>('/media-vault/share-text', {
    method: 'POST',
    body: JSON.stringify({ media_ids: mediaIds }),
  })
}

export function sendMediaShareToTelegram(mediaIds: number[]) {
  return request<{ sent: boolean; length: number }>('/media-vault/share/telegram', {
    method: 'POST',
    body: JSON.stringify({ media_ids: mediaIds }),
  })
}

export function getQuickOfflineCategories() {
  return request<{ items: QuickOfflineCategory[] }>('/quick-offline/categories')
}

export function submitQuickOffline(payload: {
  links: string[]
  save_path: string
  media_type: 'movie' | 'series'
  season?: number | null
  title?: string
}) {
  return request<{
    submitted: number
    failed: number
    invalid: string[]
    save_path: string
    mode: string
  }>('/quick-offline/submit', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function getPendingSeriesReviews() {
  return request<{ items: SeriesPendingReview[] }>('/series-organizer/pending')
}

export function previewSeriesOrganize(payload: {
  source_path: string
  save_path: string
  series_name?: string
  season: number
  episode_overrides?: string[]
  filenames?: string[]
}) {
  return request<{
    source_path: string
    save_path: string
    series_name: string
    season: number
    season_path: string
    files: SeriesPlanFile[]
  }>('/series-organizer/preview', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function applySeriesOrganize(payload: {
  source_path: string
  save_path: string
  series_name: string
  season: number
  files: string[]
  episodes: string[]
  task_id?: string | null
  download_url?: string
}) {
  return request<{
    season_path: string
    created: string[]
    skipped: string[]
    strm_written: number
    emby_notified: boolean
  }>('/series-organizer/apply', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}
