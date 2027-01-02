// The typed client for the sidecar API. Every screen goes through it; it only ever talks to the preload bridge.

export type JobRow = {
  job_id: string
  title: string | null
  company: string | null
  location: string | null
  score: number | null
  status: string
  review_reason: string[] | null
  released_at: string | null
  apply_url: string | null
  url: string | null
}

export type JobList = { view: string; total: number; items: JobRow[] }

export type SkillFeature = { skill: string; req: string; nearest: string | null; s: number; fit: number; band: string }

export type JobDetail = JobRow & {
  description: string | null
  skills: { name: string; requirement: string; source: string }[] | null
  score_features: { skills?: SkillFeature[]; coverage?: number; gap_distance?: number; domain_bucket?: string } | null
  domain_bucket: string | null
  legitimacy: string | null
  date_posted: string | null
  status_detail: string | null
  /** 1 to 5 by the star lines in use; null with no score. */
  stars: number | null
}

export type Run = {
  id: string
  stage: string
  state: 'running' | 'ok' | 'failed'
  exit_code: number | null
  started_at: string
  finished_at: string | null
  log: string[]
}

/** The run from the one button. `stopped`: the next start goes on with it when `goes_on`. */
export type WholeRun = {
  state: 'never' | 'running' | 'stopped' | 'done'
  goes_on?: boolean
  started_at?: string
  finished_at?: string | null
  searching?: boolean
  search?: { done: number; total: number; reading: string[]; seconds_left: number } | null
  step?: string | null
  rounds?: number
  seconds_left?: number | null
  good?: number
  ready?: number
  problems?: Record<string, string>
}

/** One job of the Run page's lists. */
export type RunJob = {
  job_id: string
  title: string | null
  company: string | null
  location: string | null
  score: number | null
  ready: boolean
  making: boolean
  checkable: boolean
  /** 1 to 5 by the star lines in use; null with no score. */
  stars: number | null
  first_seen_at: string
  last_seen_at: string
}
export type Section = 'new' | 'earlier'
export type Found = '24h' | '3d' | '7d' | 'any'
export type RunPage = { section: Section; total: number; items: RunJob[]; making: boolean; problem: string | null }
export type Why = { lines: string[]; have: string[] }
export type ResumeLine = { entry: string; point: string; text: string }
export type LetterText = { text: string; greeting: string; closing: string; name: string; edited: boolean }
export type FormField = { label: string; class: string; category?: string; value?: string | null }

/** One application (or skipped job) on Home. Days are "YYYY-MM-DD". */
export type AppItem = {
  job_id: string
  title: string | null
  company: string | null
  location: string | null
  stage: 'waiting' | 'replied' | 'interview' | 'offer' | 'hired' | 'rejected' | 'no_answer' | 'withdrew' | 'skipped'
  label: string
  reason: string | null
  applied: string | null
  day: string
  needs: { kind: NeedKind; line: string } | null
  tabs: HomeTab[]
}
export type NeedKind = 'no_answer' | 'interview' | 'offer'
export type HomeTab = 'active' | 'waiting' | 'interviews' | 'closed'
export type Home = {
  summary: { open: number; waiting: number; interviews: number; offer: number; closed: number }
  needs: { kind: NeedKind; count: number; title: string; hint: string }[]
  items: AppItem[]
  last_run: string | null
}
export type Step = { label: string; day: string | null; state: 'done' | 'current' | 'next' | 'ended' | 'off' }
export type Contact = { id: number; name: string; about: string | null; link: string | null }
export type Application = AppItem & {
  tracker: Step[]
  can_pass: boolean
  history: { id: number | null; day: string; text: string; result: 'waiting' | 'passed' | null }[]
  last_update: number | null
  notes: { day: string; text: string }[]
  contacts: Contact[]
  from_posting: string[]
}
export type UpdateKind = 'replied' | 'interview' | 'passed' | 'offer' | 'hired' | 'rejected' | 'no_answer' | 'withdrew' | 'note'

export type Status = {
  jobs: Record<string, number>
  usage: { provider: string; model: string; calls: number; exhausted: boolean }[]
  latest_audit: string | null
  runs: Run[]
}

export type Packet = { job_id: string; folder: string; files: string[]; flags: string[]; artifacts: unknown[] }

export type ProfileEntry = { name: string; type: string; points: number; lines: number; printed: string[]; text: string }
/** A section has its text, or its entries when it is made of them. The section "" is the name and contact header. */
export type ProfileSection = { section: string; text: string | null; entries: ProfileEntry[] }
export type Profile = { hash: string; updated: string | null; sections: ProfileSection[] }
export type ProfileEdit = {
  section: string
  name: string | null
  text: string
  skills: Record<string, string>
  /** The points whose lines are printed; null: the owner has not chosen yet. */
  approve: string[] | null
  /** Save the new facts and leave the lines as they are in the profile. */
  keep_old?: boolean
  base: string
}
export type ProfileProblem = { line: number | null; why: string }
/** A résumé line of the text: `printed` when it is in the set, `fresh` when the profile does not have these words. */
export type ProfileLine = {
  point: string
  line: string
  covers: string[]
  printed: boolean
  fresh: boolean
  problems: string[]
  warnings: string[]
}
export type ProfileCheck = {
  ok: boolean
  text: string
  problems: ProfileProblem[]
  new_skills: string[]
  old_lines: { point: string; line: string }[]
  lines: ProfileLine[]
  max_lines: number
  uncovered: string[]
  blocked: string[]
  notes: string[]
  changes: { where: string; before: string; after: string }[]
  changed: boolean
  skills_changed: boolean
}
/** Whether job scores still use other skills than the profile's, and the skills the owner must be asked about first. */
export type RescoreNeeded = { needed: boolean; jobs: number; links: { token: string; node: string }[] }
export type PromptKind = 'project' | 'job' | 'certification'

export type FieldKey = 'agent_llm' | 'backend' | 'data' | 'ml' | 'generic_swe' | 'other'
export type TitleLists = { keep: string[]; drop: string[]; off_field: string[]; off_field_unless: string[] }
/** Where a list the run uses comes from: worked out from the roles or the level, changed by hand, or the starting list. */
export type SetFrom = 'roles' | 'level' | 'hand' | 'start'
export type Sets = {
  indeed: { from: SetFrom; value: string[] }
  linkedin: { from: SetFrom; value: string[] }
  titles: { from: SetFrom; value: TitleLists | null }
  fields: { from: SetFrom; value: FieldLevels }
}
/** How much jobs in a field count (#95); a field not listed counts least. */
export type FieldLevel = 'main' | 'high' | 'medium' | 'low'
export type FieldLevels = Partial<Record<FieldKey, FieldLevel>>
/** A change of the Main fields while ratings belong to them: nothing was saved. */
export type SwitchWarning = { switch: { from: string[]; to: string[] } }
export type Site = 'indeed' | 'linkedin'
export type RolesView = {
  picked: { name: string; field: string | null }[]
  related: { name: string; field: string | null; ticked: boolean }[]
  posted: Record<Site, number>
  sets: Sets
  fields: Record<FieldKey, string>
  field_levels: FieldLevel[]
  field_most: Partial<Record<FieldLevel, number>>
  caps: Record<Site, number>
}
export type RolesSave = {
  picked: string[]
  also: string[]
  posted: Record<Site, number>
  by_hand: Partial<Record<keyof Sets, unknown>>
  switch_ok?: boolean
}
export type ScoreLevel = { stars: number; from: number | null; below: number | null; jobs: number; rated: boolean; resume: boolean }
export type ScoreView = {
  fields: string[]
  ratings: number
  next_in: number
  mode: 'auto' | 'manual'
  levels: ScoreLevel[]
  learned_lines: (number | null)[]
  hand_lines: (number | null)[]
  resume_from: number
  weights: { field: number; missing_skill: number; covered_from: number; nice_to_have: number }
}
export type ScoreSave = { mode: 'auto' | 'manual'; lines?: number[]; resume_from: number }
export type LibraryRole = { name: string; field: string; jobs: number }
export type Level = 'student' | '0-2' | '2-5' | '5-8' | '8+'
export type ExperienceSets = {
  years: { from: SetFrom; value: number | null }
  title_words: { from: SetFrom; value: string[] }
  opening_words: { from: SetFrom; value: string[] }
  numbers_from: { from: SetFrom; value: number | null }
  phrases: { from: SetFrom; value: string[] }
  phrases_needed: { from: SetFrom; value: number }
}
export type ExperienceView = {
  level: Level | null
  internships: boolean
  levels: Level[]
  internship_levels: Level[]
  sets: ExperienceSets
}
export type ExperienceSave = {
  level: Level | null
  internships: boolean
  by_hand: Partial<Record<keyof ExperienceSets, unknown>>
}

export type PlaceKind = 'remote' | 'hybrid' | 'onsite'
export type LocationView = {
  remote: { use: boolean; worldwide: boolean; countries: string[] }
  hybrid: { use: boolean; places: string[] }
  onsite: { use: boolean; places: string[] }
  english_only: boolean
  search_in: string | null
  search_options: { name: string; indeed: boolean }[]
}
export type LocationSave = Omit<LocationView, 'search_options'>
export type LibraryPlace = { name: string; kind: 'country' | 'city' }

export type AvoidKind = 'vague' | 'buzzword' | 'self_praise' | 'seniority' | 'filler' | 'fields'
export type AvoidGroup = {
  kind: AvoidKind
  name: string
  ticked: boolean
  /** The words in use: an unticked kind keeps only the words added to it. */
  words: string[]
  /** A few of the kind's words, also when it is unticked. */
  examples: string[]
  /** Never used (overstated seniority, fields); the other kinds are flagged. */
  refused: boolean
  set_by: 'experience' | 'roles' | null
  answers_tick: boolean
}
export type ResumeLimits = { projects: number; resumes_per_run: number; days: number }
export type ResumeView = ResumeLimits & {
  /** False until the page is saved once: until then today's checks are used. */
  given: boolean
  limits: Record<keyof ResumeLimits, [number, number]>
  groups: AvoidGroup[]
  by_answers: boolean
  removed: string[]
  added: string[]
  own: string[]
  added_fields: string[]
}
export type ResumeSave = ResumeLimits & {
  avoid: Record<AvoidKind, boolean>
  removed: string[]
  added: string[]
  own: string[]
  /** Fields the user added: a library role or any word, never used. */
  added_fields: string[]
}
export type LibraryWord = { name: string; kind: string }

export type Bridge = {
  call: (method: 'GET' | 'POST', path: string, body?: unknown) => Promise<unknown>
  sidecarStatus: () => Promise<{ state: string; detail: string }>
  onSidecarStatus: (listener: (s: { state: string; detail: string }) => void) => () => void
  openPacketFile: (jobKey: string, name: string) => Promise<void>
  openExport: (name: string) => Promise<void>
  openExternal: (url: string) => Promise<void>
  setTheme: (theme: 'system' | 'light' | 'dark') => Promise<void>
  /** Save a copy of the settings or score file; the file's name, or null when cancelled. */
  saveFile: (kind: FileKind) => Promise<string | null>
  /** Pick a file to load: its name and text, or null when cancelled. */
  pickFile: () => Promise<{ name: string; text: string } | null>
}
export type FileKind = 'settings' | 'score'
export type UploadAnswer = { ok: true; message: string } | SwitchWarning

export const STAGES = ['find', 'filter', 'extraction', 'sync', 'describe', 'scoring', 'audit', 'packets', 'forms'] as const
export type Stage = (typeof STAGES)[number]
export const VIEWS = ['ranked', 'review', 'tailored', 'queued', 'applied', 'all'] as const
export type View = (typeof VIEWS)[number]

/** A job key goes into the path as it is ("workday:acme:/job/x" keeps its slashes); only "?" and "#" are escaped. */
export function keyPath(jobKey: string): string {
  return jobKey.replace(/[?#%]/g, encodeURIComponent)
}

/** The service's own message: Electron puts "Error invoking remote method 'hiredra:call': Error: " before it. */
export function plainError(e: unknown): Error {
  const text = e instanceof Error ? e.message : String(e)
  return new Error(text.replace(/^Error invoking remote method '[^']*': (Error: )?/, ''))
}

export function makeApi(bridge: Bridge) {
  const get = <T>(path: string) => bridge.call('GET', path).catch((e: unknown) => { throw plainError(e) }) as Promise<T>
  const post = <T>(path: string, body?: unknown) =>
    bridge.call('POST', path, body).catch((e: unknown) => { throw plainError(e) }) as Promise<T>
  return {
    status: () => get<Status>('/status'),
    jobs: (view: View, limit = 200, offset = 0) => get<JobList>(`/jobs?view=${view}&limit=${limit}&offset=${offset}`),
    job: (key: string) => get<JobDetail>(`/jobs/${keyPath(key)}`),
    events: (key: string) => get<{ kind: string; at: string; detail: string | null }[]>(`/jobs/${keyPath(key)}/events`),
    release: (key: string) => post<{ ok: boolean }>(`/jobs/${keyPath(key)}/release`),
    reject: (key: string, reason = 'rejected') => post<{ ok: boolean }>(`/jobs/${keyPath(key)}/reject`, { reason }),
    wholeRun: () => get<WholeRun>('/run'),
    startWholeRun: () => post<{ ok: boolean }>('/run'),
    stopWholeRun: () => post<{ ok: boolean }>('/run/stop'),
    runs: () => get<Run[]>('/runs'),
    run: (id: string) => get<Run>(`/runs/${id}`),
    startRun: (stage: Stage, top?: number) => post<Run>(`/runs/${stage}`, top === undefined ? undefined : { top }),
    packet: (key: string) => get<Packet>(`/packets/${keyPath(key)}`),
    runJobs: (section: Section, page: number, found: Found) =>
      get<RunPage>(`/run/jobs?section=${section}&page=${page}&found=${found}`),
    checkOpen: () => post<Run>('/run/check'),
    lastCheck: () => get<Run | null>('/run/check'),
    openJob: (key: string) => post<{ making: boolean; ahead: number; problem: string | null }>(`/jobs/${keyPath(key)}/open`),
    decide: (key: string, decision: 'applied' | 'skipped', words = '') =>
      post<{ status: string }>(`/jobs/${keyPath(key)}/decide`, decision === 'applied' ? { decision, confirmation: words } : { decision, reason: words }),
    bringBack: (key: string) => post<{ status: string }>(`/jobs/${keyPath(key)}/back`),
    why: (key: string) => get<Why>(`/jobs/${keyPath(key)}/why`),
    thumbnail: (key: string) => get<{ png: string }>(`/packets/${keyPath(key)}/thumbnail`),
    resumeLines: (key: string) => get<ResumeLine[]>(`/packets/${keyPath(key)}/lines`),
    wrongLine: (key: string, line: ResumeLine) => post<{ ok: boolean }>(`/jobs/${keyPath(key)}/wrong-line`, line),
    letter: (key: string) => get<LetterText>(`/packets/${keyPath(key)}/letter`),
    saveLetter: (key: string, text: string) =>
      post<{ ok: boolean; pdf: boolean; note: string | null }>(`/packets/${keyPath(key)}/letter`, { text }),
    answers: (key: string) => get<{ fields: FormField[] }>(`/apply/${keyPath(key)}`),
    readForm: (key: string) => post<Run>(`/apply/${keyPath(key)}/scan`),
    home: () => get<Home>('/home'),
    application: (key: string) => get<Application>(`/applications/${keyPath(key)}`),
    update: (key: string, kind: UpdateKind, detail = '', day?: string) =>
      post<Application>(`/applications/${keyPath(key)}/update`, { kind, detail, day }),
    takeBack: (key: string, id: number) => post<Application>(`/applications/${keyPath(key)}/take-back`, { id }),
    saveContact: (key: string, c: { name: string; about: string; link: string; id?: number }) =>
      post<Application>(`/applications/${keyPath(key)}/contacts`, c),
    roles: () => get<RolesView>('/settings/roles'),
    saveRoles: (body: RolesSave) => post<RolesView | SwitchWarning>('/settings/roles', body),
    resetRoles: (what: keyof Sets | 'all', switch_ok = false) =>
      post<RolesView | SwitchWarning>('/settings/roles/reset', { what, switch_ok }),
    score: () => get<ScoreView>('/settings/score'),
    saveScore: (body: ScoreSave) => post<ScoreView>('/settings/score', body),
    searchRoles: (q: string) => get<LibraryRole[]>(`/library/roles?q=${encodeURIComponent(q)}`),
    experience: () => get<ExperienceView>('/settings/experience'),
    saveExperience: (body: ExperienceSave) => post<ExperienceView>('/settings/experience', body),
    resetExperience: (what: keyof ExperienceSets | 'all') => post<ExperienceView>('/settings/experience/reset', { what }),
    location: () => get<LocationView>('/settings/location'),
    saveLocation: (body: LocationSave) => post<LocationView>('/settings/location', body),
    searchPlaces: (q: string, countriesOnly = false) =>
      get<LibraryPlace[]>(`/library/places?q=${encodeURIComponent(q)}${countriesOnly ? '&countries_only=true' : ''}`),
    resume: () => get<ResumeView>('/settings/resume'),
    saveResume: (body: ResumeSave) => post<ResumeView>('/settings/resume', body),
    searchWords: (q: string) => get<LibraryWord[]>(`/library/wording?q=${encodeURIComponent(q)}`),
    profile: () => get<Profile>('/profile'),
    /** With a name: the prompt that updates that entry, its saved text included. */
    profilePrompt: (kind: PromptKind, name?: string) =>
      get<{ text: string }>(`/profile/prompt/${kind}${name === undefined ? '' : `?name=${encodeURIComponent(name)}`}`),
    checkProfile: (edit: ProfileEdit) => post<ProfileCheck>('/profile/check', edit),
    saveProfile: (edit: ProfileEdit) => post<ProfileCheck & { saved: boolean; version: string | null }>('/profile/save', edit),
    profileHistory: () => get<{ version: string; replaced_at: string }[]>('/profile/history'),
    restoreProfile: (version: string, base: string) =>
      post<{ ok: boolean; skills_changed: boolean }>('/profile/restore', { version, base }),
    rescoreNeeded: () => get<RescoreNeeded>('/profile/rescore'),
    startRescore: () => post<Run>('/runs/rescore'),
    answerLinks: (same: Record<string, boolean>) => post<{ ok: boolean }>('/profile/links', { same }),
    exportProfile: () => post<{ files: string[]; pages: number | null }>('/profile/export'),
    openExport: (name: string) => bridge.openExport(name),
    openPacketFile: (key: string, name: string) => bridge.openPacketFile(key, name),
    openExternal: (url: string) => bridge.openExternal(url),
    settingsFile: () => get<{ text: string }>('/settings/file'),
    upload: (kind: FileKind, text: string, switch_ok = false) => post<UploadAnswer>('/settings/upload', { kind, text, switch_ok }),
    saveFile: (kind: FileKind) => bridge.saveFile(kind).catch((e: unknown) => { throw plainError(e) }),
    pickFile: () => bridge.pickFile().catch((e: unknown) => { throw plainError(e) }),
    raw: { get, post }
  }
}

export type Api = ReturnType<typeof makeApi>

declare global {
  interface Window {
    hiredra: Bridge
  }
}
