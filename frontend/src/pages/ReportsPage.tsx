import React, { useEffect, useState } from 'react';
import {
  Sparkles,
  User,
  MessageSquareText,
  Plus,
  Wand2,
  Check,
  Copy,
  FolderOpen,
  Clock,
  Trash2,
  Play,
  X,
  Save,
} from 'lucide-react';
import { apiRequest, shiftDateKey, streamPost, todayDateKey } from '../api/client';
import type { AppSettings, ReportRecord, ReportTemplate, ScheduledJob } from '../types';

export const ReportsPage: React.FC = () => {
  const today = todayDateKey();
  const [reportType, setReportType] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [rangeStart, setRangeStart] = useState(`${today}T00:00`);
  const [rangeEnd, setRangeEnd] = useState(`${today}T23:59`);
  const [includeTodos, setIncludeTodos] = useState(true);
  const [includeMemories, setIncludeMemories] = useState(true);

  const [templates, setTemplates] = useState<ReportTemplate[]>([]);
  const [selectedTplId, setSelectedTplId] = useState<number | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [schedules, setSchedules] = useState<ScheduledJob[]>([]);

  const [generating, setGenerating] = useState(false);
  const [generatedMd, setGeneratedMd] = useState('');
  const [currentReport, setCurrentReport] = useState<ReportRecord | null>(null);
  const [toast, setToast] = useState('');

  // Modals
  const [showProfile, setShowProfile] = useState(false);
  const [showInstr, setShowInstr] = useState(false);
  const [showCreateTpl, setShowCreateTpl] = useState(false);
  const [showAiTpl, setShowAiTpl] = useState(false);
  const [showScheduleModal, setShowScheduleModal] = useState(false);

  const [profileForm, setProfileForm] = useState({ name: '', role: '', team: '', writing_style: '' });
  const [instrText, setInstrText] = useState('');
  const [newTpl, setNewTpl] = useState({
    name: '',
    description: '',
    report_type: 'all',
    preview_outline: '',
    system_prompt: '',
  });
  const [aiTplReq, setAiTplReq] = useState('');
  const [aiTplLoading, setAiTplLoading] = useState(false);

  const [jobForm, setJobForm] = useState({
    name: '每日下班自动日报',
    report_type: 'daily' as 'daily' | 'weekly' | 'monthly',
    run_time: '18:00',
    weekday: 5,
    month_day: -1,
    template_id: 1,
    output_dir: '',
    filename_pattern: '{type}_{date}.md',
    overwrite_existing: true,
    catch_up_missed: true,
  });

  const notify = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 3500);
  };

  const loadAll = async () => {
    const [tRes, sRes, jRes] = await Promise.all([
      apiRequest<{ items: ReportTemplate[] }>('/api/templates'),
      apiRequest<AppSettings>('/api/settings'),
      apiRequest<{ items: ScheduledJob[] }>('/api/schedules'),
    ]);
    setTemplates(tRes.items);
    if (!selectedTplId && tRes.items.length > 0) {
      setSelectedTplId(tRes.items[0].id);
      setJobForm((prev) => ({ ...prev, template_id: tRes.items[0].id }));
    }
    setSettings(sRes);
    setProfileForm(sRes.user_profile);
    setInstrText(sRes.custom_instruction || '');
    setJobForm((prev) => ({
      ...prev,
      output_dir: prev.output_dir || sRes.default_report_output_dir || '',
    }));
    setSchedules(jRes.items);
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSelectReportType = (rt: 'daily' | 'weekly' | 'monthly') => {
    setReportType(rt);
    const t = todayDateKey();
    if (rt === 'daily') {
      setRangeStart(`${t}T00:00`);
      setRangeEnd(`${t}T23:59`);
    } else if (rt === 'weekly') {
      const now = new Date();
      const delta = (now.getDay() + 6) % 7;
      setRangeStart(`${shiftDateKey(t, -delta)}T00:00`);
      setRangeEnd(`${t}T23:59`);
    } else {
      setRangeStart(`${t.slice(0, 8)}01T00:00`);
      setRangeEnd(`${t}T23:59`);
    }
  };

  const selectedTemplate = templates.find((t) => t.id === selectedTplId) || templates[0] || null;

  const handleGenerate = async () => {
    if (generating) return;
    setGenerating(true);
    setGeneratedMd('');
    setCurrentReport(null);
    try {
      await streamPost(
        '/api/reports/generate',
        {
          report_type: reportType,
          range_start: rangeStart.replace('T', ' '),
          range_end: rangeEnd.replace('T', ' '),
          template_id: selectedTemplate?.id || null,
          custom_instruction: instrText,
          include_todos: includeTodos,
          include_memories: includeMemories,
          stream: true,
        },
        (evt) => {
          if (evt.event === 'chunk') {
            setGeneratedMd((prev) => prev + evt.content);
          } else if (evt.event === 'done' && evt.report) {
            setCurrentReport(evt.report);
            setGeneratedMd(evt.report.content_md);
            notify('报告生成完成并已存入「历史报告」');
          } else if (evt.event === 'error') {
            notify(`生成失败：${evt.error}`);
          }
        }
      );
    } catch (e: any) {
      notify(e.message);
    } finally {
      setGenerating(false);
    }
  };

  const handleSaveEditedReport = async () => {
    if (!currentReport) return;
    const updated = await apiRequest<ReportRecord>(`/api/reports/${currentReport.id}`, {
      method: 'PATCH',
      body: JSON.stringify({ content_md: generatedMd }),
    });
    setCurrentReport(updated);
    notify('修改已保存到历史报告');
  };

  const handleExportCurrent = async () => {
    if (!currentReport) return;
    await handleSaveEditedReport();
    const res = await apiRequest<{ path: string }>(`/api/reports/${currentReport.id}/export`, {
      method: 'POST',
      body: JSON.stringify({
        output_dir: settings?.default_report_output_dir || '',
        filename_pattern: '{type}_{date}.md',
      }),
    });
    notify(`已导出至：${res.path}`);
  };

  const handleCreateTemplate = async () => {
    if (!newTpl.name.trim() || !newTpl.system_prompt.trim()) return;
    const created = await apiRequest<ReportTemplate>('/api/templates', {
      method: 'POST',
      body: JSON.stringify(newTpl),
    });
    setShowCreateTpl(false);
    setNewTpl({ name: '', description: '', report_type: 'all', preview_outline: '', system_prompt: '' });
    await loadAll();
    setSelectedTplId(created.id);
    notify(`已创建模板「${created.name}」`);
  };

  const handleAiTemplate = async () => {
    if (!aiTplReq.trim()) return;
    setAiTplLoading(true);
    try {
      const created = await apiRequest<ReportTemplate>('/api/templates/ai-generate', {
        method: 'POST',
        body: JSON.stringify({ requirement: aiTplReq }),
      });
      setShowAiTpl(false);
      setAiTplReq('');
      await loadAll();
      setSelectedTplId(created.id);
      notify(`AI 已生成模板「${created.name}」`);
    } catch (e: any) {
      notify(e.message);
    } finally {
      setAiTplLoading(false);
    }
  };

  const handlePickFolder = async () => {
    const res = await apiRequest<{ path: string }>('/api/system/pick-folder', {
      method: 'POST',
      body: JSON.stringify({ initial_dir: jobForm.output_dir }),
    });
    if (res.path) setJobForm((prev) => ({ ...prev, output_dir: res.path }));
  };

  const handleCreateSchedule = async () => {
    await apiRequest('/api/schedules', {
      method: 'POST',
      body: JSON.stringify({
        ...jobForm,
        schedule_kind: jobForm.report_type,
      }),
    });
    setShowScheduleModal(false);
    await loadAll();
    notify('定时生成规则已创建');
  };

  const handleRunJobNow = async (jobId: number) => {
    const res = await apiRequest<{ ok: boolean; output_path?: string; error?: string }>(
      `/api/schedules/${jobId}/run-now`,
      { method: 'POST', body: JSON.stringify({}) }
    );
    await loadAll();
    if (res.ok) notify(`定时任务试跑成功，已写入：${res.output_path}`);
    else notify(`试跑失败：${res.error}`);
  };

  return (
    <div className="space-y-5">
      {/* Header matching screenshot 3 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <Sparkles className="h-5 w-5 text-emerald-600" /> 报告配置
          </h1>
          <p className="text-xs text-slate-500">配置参数后点击生成，AI 将基于本地工作记录自动撰写报告，也支持定时自动导出到固定目录</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setShowProfile(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <User className="h-3.5 w-3.5" /> 我的资料
          </button>
          <button
            onClick={() => setShowInstr(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <MessageSquareText className="h-3.5 w-3.5" /> 自定义指令
          </button>
          <button
            onClick={handleGenerate}
            disabled={generating}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5" />
            {generating ? '正在生成报告...' : '开始生成报告'}
          </button>
        </div>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">
          {toast}
        </div>
      )}

      {/* Main 2-column area */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="space-y-5 xl:col-span-8">
          {/* Type & Range */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
            <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
              <div className="md:col-span-4">
                <div className="text-xs font-semibold text-slate-800">报告类型</div>
                <div className="mt-0.5 text-[11px] text-slate-400">选择要生成的报告周期</div>
                <div className="mt-3 flex gap-2">
                  {(
                    [
                      ['daily', '日报'],
                      ['weekly', '周报'],
                      ['monthly', '月报'],
                    ] as const
                  ).map(([k, lbl]) => (
                    <button
                      key={k}
                      onClick={() => handleSelectReportType(k)}
                      className={`rounded-xl px-4 py-1.5 text-xs font-medium border transition ${
                        reportType === k
                          ? 'border-emerald-500 bg-emerald-50 text-emerald-700'
                          : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>

              <div className="md:col-span-8">
                <div className="text-xs font-semibold text-slate-800">时间范围</div>
                <div className="mt-0.5 text-[11px] text-slate-400">可指定报告覆盖的日期和时间，默认包含全天</div>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <input
                    type="datetime-local"
                    value={rangeStart}
                    onChange={(e) => setRangeStart(e.target.value)}
                    className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs outline-none focus:border-emerald-500 focus:bg-white"
                  />
                  <span className="text-xs text-slate-400">至</span>
                  <input
                    type="datetime-local"
                    value={rangeEnd}
                    onChange={(e) => setRangeEnd(e.target.value)}
                    className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs outline-none focus:border-emerald-500 focus:bg-white"
                  />
                  <label className="ml-2 inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                    <input
                      type="checkbox"
                      checked={includeTodos}
                      onChange={(e) => setIncludeTodos(e.target.checked)}
                      className="accent-emerald-600"
                    />
                    附带未完成待办
                  </label>
                  <label className="ml-2 inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                    <input
                      type="checkbox"
                      checked={includeMemories}
                      onChange={(e) => setIncludeMemories(e.target.checked)}
                      className="accent-emerald-600"
                    />
                    融合长期记忆与 AI 对话轨迹
                  </label>
                </div>
              </div>
            </div>
          </div>

          {/* Template Grid */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-800">选择报告模板</h2>
                <p className="text-[11px] text-slate-400">选择合适的模板，AI 将为你生成更贴合需求的报告</p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setShowCreateTpl(true)}
                  className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
                >
                  <Plus className="h-3.5 w-3.5" /> 创建模板
                </button>
                <button
                  onClick={() => setShowAiTpl(true)}
                  className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
                >
                  <Wand2 className="h-3.5 w-3.5" /> AI做模板
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {templates.map((tpl) => {
                const active = selectedTemplate?.id === tpl.id;
                return (
                  <div
                    key={tpl.id}
                    onClick={() => setSelectedTplId(tpl.id)}
                    className={`relative cursor-pointer rounded-xl border p-4 transition ${
                      active
                        ? 'border-emerald-500 bg-emerald-50/40 ring-1 ring-emerald-500/30'
                        : 'border-slate-200/80 bg-white hover:border-emerald-300'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="text-sm font-semibold text-slate-800">{tpl.name}</div>
                      {active && (
                        <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-600 text-white">
                          <Check className="h-3 w-3" />
                        </span>
                      )}
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-slate-500">
                      {tpl.description || '自定义汇报模板'}
                    </p>
                    <div className="mt-3 flex items-center justify-between">
                      <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                        {tpl.is_builtin ? '本地内置' : '自定义模板'}
                      </span>
                      {!tpl.is_builtin && (
                        <button
                          onClick={async (e) => {
                            e.stopPropagation();
                            await apiRequest(`/api/templates/${tpl.id}`, { method: 'DELETE' });
                            loadAll();
                          }}
                          className="text-slate-400 hover:text-red-500"
                          title="删除模板"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right Template Preview */}
        <div className="xl:col-span-4">
          <div className="sticky top-4 rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-800">模板预览</h2>
            {selectedTemplate ? (
              <div className="mt-4 space-y-4">
                <div className="rounded-xl bg-emerald-50/50 p-3.5 border border-emerald-100">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">{selectedTemplate.name}</span>
                    <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-700">
                      {selectedTemplate.is_builtin ? '内置模板' : '自定义'}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-500">
                    时间范围：{rangeStart.replace('T', ' ')} 至 {rangeEnd.replace('T', ' ')}
                  </div>
                </div>
                <pre className="whitespace-pre-wrap rounded-xl bg-slate-50 p-4 font-sans text-xs leading-6 text-slate-700 border border-slate-100">
                  {selectedTemplate.preview_outline || selectedTemplate.system_prompt}
                </pre>
                <p className="text-center text-[11px] text-slate-400">实际内容将基于你的本地工作记录自动生成</p>
              </div>
            ) : (
              <div className="py-12 text-center text-xs text-slate-400">请选择左侧模板</div>
            )}
          </div>
        </div>
      </div>

      {/* Generated Report Editor */}
      {(generatedMd || generating) && (
        <div className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-slate-900">
              生成结果（可直接编辑后复制或导出）
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={async () => {
                  await navigator.clipboard.writeText(generatedMd);
                  notify('已复制报告全文到剪贴板');
                }}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
              >
                <Copy className="h-3.5 w-3.5" /> 一键复制
              </button>
              <button
                onClick={handleSaveEditedReport}
                disabled={!currentReport}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-40"
              >
                <Save className="h-3.5 w-3.5" /> 保存修改
              </button>
              <button
                onClick={handleExportCurrent}
                disabled={!currentReport}
                className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-40"
              >
                <FolderOpen className="h-3.5 w-3.5" /> 导出到固定目录
              </button>
            </div>
          </div>
          {generating && !generatedMd && (
            <div className="rounded-xl border border-emerald-100 bg-emerald-50/70 px-3.5 py-2.5 text-xs text-emerald-700">
              模型正在分析今日活动记录并组织内容（思考型模型可能需要 15~45 秒才开始输出正文），请稍候...
            </div>
          )}
          <textarea
            value={generatedMd}
            onChange={(e) => setGeneratedMd(e.target.value)}
            placeholder={generating ? '正在生成报告正文...' : ''}
            rows={14}
            className="w-full rounded-xl border border-slate-200 bg-slate-50/50 p-4 font-mono text-xs leading-6 text-slate-800 outline-none focus:border-emerald-500 focus:bg-white"
          />
        </div>
      )}

      {/* Scheduled Auto-Export Section */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <Clock className="h-4 w-4 text-emerald-600" /> 定时自动汇总与固定目录输出
            </h2>
            <p className="text-[11px] text-slate-400">
              到点自动按选定模板生成日报/周报/月报，并自动保存为 Markdown 文件到指定本地路径
            </p>
          </div>
          <button
            onClick={() => setShowScheduleModal(true)}
            className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-700"
          >
            <Plus className="h-3.5 w-3.5" /> 新增定时任务
          </button>
        </div>

        {schedules.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-xs text-slate-400">
            暂未配置定时任务。点击「新增定时任务」即可每天下班前自动汇总并落盘到固定文件夹。
          </div>
        ) : (
          <div className="space-y-2.5">
            {schedules.map((job) => (
              <div
                key={job.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/70 bg-slate-50/50 p-3.5"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-800">{job.name}</span>
                    <span className="rounded bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 border border-emerald-100">
                      {job.report_type === 'daily'
                        ? `每日 ${job.run_time}`
                        : job.report_type === 'weekly'
                        ? `每周${['', '一', '二', '三', '四', '五', '六', '日'][job.weekday || 5]} ${job.run_time}`
                        : `每月${job.month_day === -1 ? '月末' : `${job.month_day}日`} ${job.run_time}`}
                    </span>
                    {job.last_status && (
                      <span className="text-[11px] text-slate-400">上次状态：{job.last_status}</span>
                    )}
                  </div>
                  <div className="text-xs text-slate-500">
                    输出路径：<span className="font-mono text-slate-700">{job.output_dir}\{job.filename_pattern}</span>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                    <input
                      type="checkbox"
                      checked={Boolean(job.enabled)}
                      onChange={async (e) => {
                        await apiRequest(`/api/schedules/${job.id}`, {
                          method: 'PATCH',
                          body: JSON.stringify({ enabled: e.target.checked }),
                        });
                        loadAll();
                      }}
                      className="accent-emerald-600"
                    />
                    启用
                  </label>
                  <button
                    onClick={() => handleRunJobNow(job.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    <Play className="h-3 w-3 text-emerald-600" /> 立即执行
                  </button>
                  <button
                    onClick={() =>
                      apiRequest('/api/system/open-folder', {
                        method: 'POST',
                        body: JSON.stringify({ path: job.output_dir }),
                      })
                    }
                    className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-500 hover:text-slate-800"
                    title="打开输出目录"
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={async () => {
                      await apiRequest(`/api/schedules/${job.id}`, { method: 'DELETE' });
                      loadAll();
                    }}
                    className="rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Modals: Profile, Custom Instruction, Create Template, AI Template, Schedule */}
      {showProfile && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl space-y-3">
            <h3 className="text-base font-semibold">我的资料（用于让报告更贴合你的角色）</h3>
            <input
              placeholder="姓名 / 称呼"
              value={profileForm.name}
              onChange={(e) => setProfileForm({ ...profileForm, name: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <input
              placeholder="岗位（如：后端研发工程师 / 产品经理）"
              value={profileForm.role}
              onChange={(e) => setProfileForm({ ...profileForm, role: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <input
              placeholder="所属团队 / 部门"
              value={profileForm.team}
              onChange={(e) => setProfileForm({ ...profileForm, team: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <textarea
              rows={3}
              placeholder="汇报偏好风格"
              value={profileForm.writing_style}
              onChange={(e) => setProfileForm({ ...profileForm, writing_style: e.target.value })}
              className="w-full rounded-xl border border-slate-200 p-3 text-sm"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setShowProfile(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button
                onClick={async () => {
                  await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ user_profile: profileForm }) });
                  setShowProfile(false);
                  notify('个人资料已保存');
                }}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white"
              >
                保存
              </button>
            </div>
          </div>
        </div>
      )}

      {showInstr && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl space-y-3">
            <h3 className="text-base font-semibold">自定义指令</h3>
            <p className="text-xs text-slate-500">每次生成报告时都会附带以下个性化指令</p>
            <textarea
              rows={5}
              value={instrText}
              onChange={(e) => setInstrText(e.target.value)}
              placeholder="例如：不要出现具体代码文件名，统一用业务模块名表述；每条控制在 30 字以内。"
              className="w-full rounded-xl border border-slate-200 p-3 text-sm"
            />
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowInstr(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button
                onClick={async () => {
                  await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ custom_instruction: instrText }) });
                  setShowInstr(false);
                  notify('自定义指令已保存');
                }}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white"
              >
                保存
              </button>
            </div>
          </div>
        </div>
      )}

      {showCreateTpl && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-3">
            <h3 className="text-base font-semibold">创建自定义报告模板</h3>
            <input
              placeholder="模板名称"
              value={newTpl.name}
              onChange={(e) => setNewTpl({ ...newTpl, name: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <input
              placeholder="一句话简介"
              value={newTpl.description}
              onChange={(e) => setNewTpl({ ...newTpl, description: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <textarea
              rows={3}
              placeholder="模板预览大纲（展示在右侧预览区）"
              value={newTpl.preview_outline}
              onChange={(e) => setNewTpl({ ...newTpl, preview_outline: e.target.value })}
              className="w-full rounded-xl border border-slate-200 p-3 text-xs"
            />
            <textarea
              rows={4}
              placeholder="给 AI 的详细排版和总结要求（Prompt）"
              value={newTpl.system_prompt}
              onChange={(e) => setNewTpl({ ...newTpl, system_prompt: e.target.value })}
              className="w-full rounded-xl border border-slate-200 p-3 text-xs"
            />
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowCreateTpl(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button onClick={handleCreateTemplate} className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white">
                保存模板
              </button>
            </div>
          </div>
        </div>
      )}

      {showAiTpl && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold">AI 做模板</h3>
              <button onClick={() => setShowAiTpl(false)}><X className="h-4 w-4 text-slate-400" /></button>
            </div>
            <p className="text-xs text-slate-500">描述你想要的汇报格式，或直接粘贴一份你们团队的历史日报样板，AI 自动生成可复用模板。</p>
            <textarea
              rows={5}
              value={aiTplReq}
              onChange={(e) => setAiTplReq(e.target.value)}
              placeholder="例如：我是游戏技术美术，每天需要汇报：1. 资产处理进度 2. 工具脚本开发 3. 渲染/骨骼排查问题 4. 明日排期..."
              className="w-full rounded-xl border border-slate-200 p-3 text-sm"
            />
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowAiTpl(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button
                onClick={handleAiTemplate}
                disabled={aiTplLoading}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white disabled:opacity-50"
              >
                {aiTplLoading ? 'AI 构建中...' : '生成并保存模板'}
              </button>
            </div>
          </div>
        </div>
      )}

      {showScheduleModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-3.5">
            <h3 className="text-base font-semibold">新增定时自动总结任务</h3>
            <input
              placeholder="任务名称"
              value={jobForm.name}
              onChange={(e) => setJobForm({ ...jobForm, name: e.target.value })}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
            />
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-slate-600">
                报告周期
                <select
                  value={jobForm.report_type}
                  onChange={(e) => setJobForm({ ...jobForm, report_type: e.target.value as any })}
                  className="mt-1 w-full rounded-xl border border-slate-200 px-2.5 py-2 text-xs"
                >
                  <option value="daily">每日自动生成（日报）</option>
                  <option value="weekly">每周自动生成（周报）</option>
                  <option value="monthly">每月自动生成（月报）</option>
                </select>
              </label>
              <label className="text-xs text-slate-600">
                执行时间
                <input
                  type="time"
                  value={jobForm.run_time}
                  onChange={(e) => setJobForm({ ...jobForm, run_time: e.target.value })}
                  className="mt-1 w-full rounded-xl border border-slate-200 px-2.5 py-1.5 text-xs"
                />
              </label>
            </div>
            {jobForm.report_type === 'weekly' && (
              <label className="block text-xs text-slate-600">
                每周几触发
                <select
                  value={jobForm.weekday}
                  onChange={(e) => setJobForm({ ...jobForm, weekday: Number(e.target.value) })}
                  className="mt-1 w-full rounded-xl border border-slate-200 px-2.5 py-2 text-xs"
                >
                  {['周一', '周二', '周三', '周四', '周五', '周六', '周日'].map((w, i) => (
                    <option key={w} value={i + 1}>{w}</option>
                  ))}
                </select>
              </label>
            )}
            <label className="block text-xs text-slate-600">
              使用模板
              <select
                value={jobForm.template_id}
                onChange={(e) => setJobForm({ ...jobForm, template_id: Number(e.target.value) })}
                className="mt-1 w-full rounded-xl border border-slate-200 px-2.5 py-2 text-xs"
              >
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>
            <label className="block text-xs text-slate-600">
              固定输出文件夹
              <div className="mt-1 flex gap-2">
                <input
                  value={jobForm.output_dir}
                  onChange={(e) => setJobForm({ ...jobForm, output_dir: e.target.value })}
                  placeholder="例如：E:\工作日报\自动导出"
                  className="flex-1 rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
                />
                <button
                  type="button"
                  onClick={handlePickFolder}
                  className="rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-700 hover:bg-slate-50"
                >
                  选择目录
                </button>
              </div>
            </label>
            <label className="block text-xs text-slate-600">
              文件名规则（支持 {'{type}'} / {'{date}'} / {'{datetime}'} / {'{template}'}）
              <input
                value={jobForm.filename_pattern}
                onChange={(e) => setJobForm({ ...jobForm, filename_pattern: e.target.value })}
                className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
              />
            </label>
            <div className="flex gap-5 text-xs text-slate-600">
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={jobForm.overwrite_existing}
                  onChange={(e) => setJobForm({ ...jobForm, overwrite_existing: e.target.checked })}
                  className="accent-emerald-600"
                />
                同名文件覆盖
              </label>
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={jobForm.catch_up_missed}
                  onChange={(e) => setJobForm({ ...jobForm, catch_up_missed: e.target.checked })}
                  className="accent-emerald-600"
                />
                错过时间后当日开机补生成
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setShowScheduleModal(false)} className="rounded-xl border border-slate-200 px-4 py-2 text-xs">
                取消
              </button>
              <button onClick={handleCreateSchedule} className="rounded-xl bg-emerald-600 px-4 py-2 text-xs text-white">
                保存定时任务
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
