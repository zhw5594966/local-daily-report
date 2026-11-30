import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'

export const name = 'daily-report-assistant'
export const inject = ['tools']

function resolveConfig(raw = {}) {
  return {
    serverUrl: typeof raw.serverUrl === 'string' && raw.serverUrl.trim() ? raw.serverUrl.trim() : 'http://127.0.0.1:18765',
    appDir: typeof raw.appDir === 'string' && raw.appDir.trim() ? raw.appDir.trim() : 'E:\\AI\\本地日报软件',
    autoStartBackend: raw.autoStartBackend !== false,
  }
}

function todayKey() {
  const d = new Date()
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

async function fetchJson(baseUrl, path, options = {}, signal) {
  const url = `${baseUrl.replace(/\/+$/, '')}${path}`
  const res = await fetch(url, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    signal,
  })
  const text = await res.text()
  let data = {}
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { raw: text }
  }
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}: ${text.slice(0, 200)}`)
  }
  return data
}

async function ensureBackendRunning(config, signal) {
  try {
    return await fetchJson(config.serverUrl, '/api/status', { method: 'GET' }, signal)
  } catch (err) {
    if (!config.autoStartBackend) {
      throw new Error(`本地日报助手服务未运行 (${config.serverUrl})：${err.message}`)
    }
  }

  const pyw = 'D:\\indra-ocr-tool\\runtime\\pythonw.exe'
  const py = existsSync(pyw) ? pyw : 'pythonw'
  const entry = join(config.appDir, 'run_server.py')
  if (!existsSync(entry)) {
    throw new Error(`未找到服务入口脚本：${entry}`)
  }

  const child = spawn(py, [entry], {
    cwd: config.appDir,
    detached: true,
    stdio: 'ignore',
    windowsHide: true,
  })
  child.unref()

  for (let i = 0; i < 16; i++) {
    await new Promise((r) => setTimeout(r, 350))
    if (signal?.aborted) throw new Error('已取消启动本地日报助手服务')
    try {
      return await fetchJson(config.serverUrl, '/api/status', { method: 'GET' }, signal)
    } catch {
      // wait for startup
    }
  }
  throw new Error(`已尝试启动本地日报助手，但 ${config.serverUrl} 未在预期时间内响应`)
}

function renderJson(_args, value) {
  return [{ type: 'text', text: JSON.stringify(value, null, 2) }]
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)

  ctx.tools.register({
    name: 'daily_report_status',
    description: 'Check the Local Daily Report Assistant status, including collector state, local indra-ocr readiness, current window, and today focus KPIs.',
    parameters: {
      type: 'object',
      properties: {},
    },
    output: {
      schema: { type: 'object' },
      render: renderJson,
    },
    async execute(_args, exec) {
      const status = await ensureBackendRunning(config, exec?.signal)
      const dashboard = await fetchJson(config.serverUrl, '/api/dashboard/today', { method: 'GET' }, exec?.signal)
      return {
        serverUrl: config.serverUrl,
        collectorRunning: Boolean(status.running),
        paused: Boolean(status.paused),
        ocrReady: Boolean(status.ocr?.ready),
        currentWindow: status.current_window || {},
        today: {
          date: dashboard.date_key,
          recordCount: dashboard.record_count,
          focusHours: dashboard.focus_hours,
          primaryWork: dashboard.primary_work,
          overview: dashboard.overview_text,
        },
      }
    },
  })

  ctx.tools.register({
    name: 'daily_report_timeline',
    description: 'Retrieve work timeline segments, focus duration, and category breakdown for a given date from the Local Daily Report Assistant.',
    parameters: {
      type: 'object',
      properties: {
        date: { type: 'string', description: 'Date in YYYY-MM-DD format; defaults to today.' },
        query: { type: 'string', description: 'Optional keyword filter.' },
        category: { type: 'string', description: 'Optional category filter (开发/沟通/会议/文档/设计/调研/其他).' },
        limit: { type: 'integer', description: 'Maximum timeline segments to return (1-60, default 30).' },
      },
    },
    output: {
      schema: { type: 'object' },
      render: renderJson,
    },
    async execute(args = {}, exec) {
      await ensureBackendRunning(config, exec?.signal)
      const date = (args.date || todayKey()).trim()
      const qs = new URLSearchParams({ date })
      if (args.query) qs.set('q', args.query)
      if (args.category) qs.set('category', args.category)
      const data = await fetchJson(config.serverUrl, `/api/timeline?${qs.toString()}`, { method: 'GET' }, exec?.signal)
      const maxItems = Math.min(60, Math.max(1, Number(args.limit || 30)))
      const segments = (data.segments || []).slice(0, maxItems).map((s) => ({
        id: s.id,
        start: new Date(s.start_ts * 1000).toTimeString().slice(0, 8),
        end: new Date(s.end_ts * 1000).toTimeString().slice(0, 8),
        app: s.primary_app,
        category: s.category,
        summary: s.summary,
        source: s.source,
      }))
      return {
        date: data.date_key,
        recordCount: data.record_count,
        focusHours: data.focus_hours,
        activeSpan: data.active_span,
        categories: data.category_distribution || [],
        truncated: (data.segments || []).length > segments.length,
        segments,
      }
    },
  })

  ctx.tools.register({
    name: 'daily_report_generate',
    description: 'Generate a daily, weekly, or monthly work report from local activity records using a built-in or custom template, and optionally export it to a fixed folder.',
    parameters: {
      type: 'object',
      properties: {
        reportType: { type: 'string', enum: ['daily', 'weekly', 'monthly'], description: 'Report period; defaults to daily.' },
        rangeStart: { type: 'string', description: 'Start date/time (YYYY-MM-DD HH:MM); defaults to start of today.' },
        rangeEnd: { type: 'string', description: 'End date/time (YYYY-MM-DD HH:MM); defaults to end of today.' },
        templateName: { type: 'string', description: 'Optional template name (e.g., 今日工作成果, 老板一分钟日报, TOP3日报).' },
        customInstruction: { type: 'string', description: 'Optional extra writing instruction.' },
        exportToDir: { type: 'string', description: 'Optional local folder path to export the generated Markdown file.' },
      },
    },
    output: {
      schema: { type: 'object' },
      render: renderJson,
    },
    async execute(args = {}, exec) {
      await ensureBackendRunning(config, exec?.signal)
      const rtype = args.reportType || 'daily'
      const today = todayKey()
      const rangeStart = args.rangeStart || `${today} 00:00`
      const rangeEnd = args.rangeEnd || `${today} 23:59`

      let templateId = null
      if (args.templateName) {
        const tpls = await fetchJson(config.serverUrl, '/api/templates', { method: 'GET' }, exec?.signal)
        const hit = (tpls.items || []).find((t) => t.name === args.templateName || t.name.includes(args.templateName))
        if (hit) templateId = hit.id
      }

      const report = await fetchJson(
        config.serverUrl,
        '/api/reports/generate',
        {
          method: 'POST',
          body: JSON.stringify({
            report_type: rtype,
            range_start: rangeStart,
            range_end: rangeEnd,
            template_id: templateId,
            custom_instruction: args.customInstruction || '',
            include_todos: true,
            stream: false,
          }),
        },
        exec?.signal,
      )

      let exportedPath = report.exported_path || null
      if (args.exportToDir) {
        const exp = await fetchJson(
          config.serverUrl,
          `/api/reports/${report.id}/export`,
          {
            method: 'POST',
            body: JSON.stringify({
              output_dir: args.exportToDir,
              filename_pattern: '{type}_{date}.md',
              overwrite_existing: true,
            }),
          },
          exec?.signal,
        )
        exportedPath = exp.path || exportedPath
      }

      return {
        reportId: report.id,
        title: report.title,
        templateName: report.template_name,
        exportedPath,
        contentMarkdown: report.content_md,
      }
    },
  })

  ctx.tools.register({
    name: 'daily_report_launch',
    description: 'Launch the Local Daily Report Assistant standalone desktop window (system tray + UI).',
    parameters: {
      type: 'object',
      properties: {},
    },
    output: {
      schema: { type: 'object' },
      render: renderJson,
    },
    async execute() {
      const pyw = 'D:\\indra-ocr-tool\\runtime\\pythonw.exe'
      const py = existsSync(pyw) ? pyw : 'pythonw'
      const entry = join(config.appDir, 'run_desktop.py')
      if (!existsSync(entry)) {
        throw new Error(`未找到桌面端启动脚本：${entry}`)
      }
      const child = spawn(py, [entry], {
        cwd: config.appDir,
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
      })
      child.unref()
      return {
        launched: true,
        entry,
        dashboardUrl: config.serverUrl,
      }
    },
  })
}
