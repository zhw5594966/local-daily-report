import React, { useEffect, useState } from 'react';
import { CheckCircle2, Clock, Cpu, FolderOpen, Plus, Save, ScanText, Trash2, Zap } from 'lucide-react';
import { apiRequest } from '../api/client';
import type { AppSettings, LlmProfile } from '../types';

const SEGMENT_PRESETS: { label: string; sec: number }[] = [
  { label: '1分钟', sec: 60 },
  { label: '3分钟', sec: 180 },
  { label: '5分钟', sec: 300 },
  { label: '10分钟', sec: 600 },
  { label: '15分钟', sec: 900 },
  { label: '30分钟', sec: 1800 },
];

function formatDurationLabel(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '0 秒';
  if (sec % 60 === 0) return `${sec / 60} 分钟`;
  if (sec > 60) return `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`;
  return `${sec} 秒`;
}

export const SettingsPage: React.FC = () => {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [toast, setToast] = useState('');
  const [testingId, setTestingId] = useState('');
  const [ocrStatus, setOcrStatus] = useState<string>('');

  const load = async () => {
    const res = await apiRequest<AppSettings>('/api/settings');
    setSettings(res);
  };

  useEffect(() => {
    load();
  }, []);

  const msg = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 4000);
  };

  if (!settings) {
    return <div className="py-12 text-center text-sm text-slate-400">正在加载配置...</div>;
  }

  const updateProfile = (idx: number, patch: Partial<LlmProfile>) => {
    const next = [...settings.llm.profiles];
    next[idx] = { ...next[idx], ...patch };
    setSettings({ ...settings, llm: { ...settings.llm, profiles: next } });
  };

  const addProfile = () => {
    const id = `custom_${Date.now()}`;
    const next: LlmProfile = {
      id,
      name: '新自定义模型',
      base_url: 'http://127.0.0.1:11434/v1',
      api_key: '',
      model: 'qwen2.5:7b',
      temperature: 0.3,
      max_tokens: 8192,
      timeout_sec: 120,
    };
    setSettings({
      ...settings,
      llm: { ...settings.llm, profiles: [...settings.llm.profiles, next] },
    });
  };

  const removeProfile = (idx: number) => {
    if (settings.llm.profiles.length <= 1) return;
    const next = settings.llm.profiles.filter((_, i) => i !== idx);
    setSettings({
      ...settings,
      llm: {
        ...settings.llm,
        profiles: next,
        summary_profile_id: next.some((p) => p.id === settings.llm.summary_profile_id)
          ? settings.llm.summary_profile_id
          : next[0].id,
        report_profile_id: next.some((p) => p.id === settings.llm.report_profile_id)
          ? settings.llm.report_profile_id
          : next[0].id,
      },
    });
  };

  const handleSave = async () => {
    const updated = await apiRequest<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    });
    setSettings(updated);
    msg('全部设置已保存生效');
  };

  const handleTestLlm = async (p: LlmProfile) => {
    setTestingId(p.id);
    try {
      const res = await apiRequest<{ ok: boolean; latency_ms?: number; reply?: string; error?: string }>(
        '/api/settings/test-llm',
        { method: 'POST', body: JSON.stringify(p) }
      );
      if (res.ok) msg(`模型「${p.name}」连接成功！延迟 ${res.latency_ms}ms，返回：${res.reply}`);
      else msg(`连接失败：${res.error}`);
    } finally {
      setTestingId('');
    }
  };

  const handleTestOcr = async () => {
    setOcrStatus('正在检测并预热本地 indra-ocr Worker...');
    const res = await apiRequest<{ ok: boolean; env?: any; error?: string }>('/api/settings/test-ocr', {
      method: 'POST',
      body: JSON.stringify({
        python_exe: settings.ocr.python_exe,
        model_dir: settings.ocr.model_dir,
      }),
    });
    if (res.ok) {
      setOcrStatus(`✅ indra-ocr 本地引擎就绪！模型加载耗时 ${res.env?.load_ms ?? 0}ms`);
    } else {
      setOcrStatus(`❌ 检测失败：${res.error}`);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-slate-900">模型与设置</h1>
          <p className="text-xs text-slate-500">接入自定义大模型、配置本地 D:\indra-ocr-tool 识别引擎与采集策略</p>
        </div>
        <button
          onClick={handleSave}
          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-emerald-700"
        >
          <Save className="h-3.5 w-3.5" /> 保存全部设置
        </button>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-800">
          {toast}
        </div>
      )}

      {/* Custom LLM Section */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <Cpu className="h-4 w-4 text-emerald-600" /> 自定义大模型配置（OpenAI 兼容协议）
            </h2>
            <p className="text-[11px] text-slate-400">
              支持 DeepSeek、OpenAI、硅基流动、通义千问、Kimi，以及本地 Ollama (`http://127.0.0.1:11434/v1`) / LM Studio（本地模型可留空 API Key）
            </p>
          </div>
          <button
            onClick={addProfile}
            className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
          >
            <Plus className="h-3.5 w-3.5" /> 添加模型配置
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 rounded-xl bg-slate-50 p-3.5 border border-slate-100">
          <label className="text-xs text-slate-600">
            时间线分段摘要模型（高频轻量）
            <select
              value={settings.llm.summary_profile_id}
              onChange={(e) =>
                setSettings({ ...settings, llm: { ...settings.llm, summary_profile_id: e.target.value } })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              {settings.llm.profiles.map((p) => (
                <option key={p.id} value={p.id}>{p.name} ({p.model})</option>
              ))}
            </select>
          </label>
          <label className="text-xs text-slate-600">
            日报 / 周报 / 月报与 AI 对话模型（高质量）
            <select
              value={settings.llm.report_profile_id}
              onChange={(e) =>
                setSettings({ ...settings, llm: { ...settings.llm, report_profile_id: e.target.value } })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              {settings.llm.profiles.map((p) => (
                <option key={p.id} value={p.id}>{p.name} ({p.model})</option>
              ))}
            </select>
          </label>
        </div>

        <div className="space-y-3">
          {settings.llm.profiles.map((p, idx) => (
            <div key={p.id} className="rounded-xl border border-slate-200/80 p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <input
                  value={p.name}
                  onChange={(e) => updateProfile(idx, { name: e.target.value })}
                  className="font-semibold text-sm text-slate-800 border-b border-transparent focus:border-emerald-500 outline-none"
                />
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => handleTestLlm(p)}
                    disabled={testingId === p.id}
                    className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs text-emerald-700 hover:bg-emerald-100 disabled:opacity-50"
                  >
                    <Zap className="h-3 w-3" /> {testingId === p.id ? '测试中...' : '测试连通性'}
                  </button>
                  {settings.llm.profiles.length > 1 && (
                    <button
                      onClick={() => removeProfile(idx)}
                      className="rounded-lg p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                <label className="text-xs text-slate-500">
                  API Base URL
                  <input
                    value={p.base_url}
                    onChange={(e) => updateProfile(idx, { base_url: e.target.value })}
                    placeholder="https://api.deepseek.com/v1"
                    className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-mono text-slate-800"
                  />
                </label>
                <label className="text-xs text-slate-500">
                  Model 名称
                  <input
                    value={p.model}
                    onChange={(e) => updateProfile(idx, { model: e.target.value })}
                    placeholder="deepseek-chat"
                    className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-mono text-slate-800"
                  />
                </label>
                <label className="text-xs text-slate-500">
                  API Key（仅存于本机数据库）
                  <input
                    type="password"
                    value={p.api_key}
                    onChange={(e) => updateProfile(idx, { api_key: e.target.value })}
                    placeholder="sk-..."
                    className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-mono text-slate-800"
                  />
                </label>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Local indra-ocr Section */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <ScanText className="h-4 w-4 text-emerald-600" /> 本地 OCR 引擎（D:\indra-ocr-tool）
            </h2>
            <p className="text-[11px] text-slate-400">
              常驻后台预热本地 ONNX 模型，屏幕有变化时内存直传识别，识别后立即释放截图
            </p>
          </div>
          <button
            onClick={handleTestOcr}
            className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
          >
            <CheckCircle2 className="h-3.5 w-3.5" /> 检测 OCR 引擎
          </button>
        </div>

        {ocrStatus && (
          <div className="rounded-xl bg-slate-50 px-3.5 py-2 text-xs text-slate-700 border border-slate-200">
            {ocrStatus}
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label className="text-xs text-slate-500">
            indra-ocr Python 运行时路径
            <input
              value={settings.ocr.python_exe}
              onChange={(e) => setSettings({ ...settings, ocr: { ...settings.ocr, python_exe: e.target.value } })}
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-mono text-slate-800"
            />
          </label>
          <label className="text-xs text-slate-500">
            indra-ocr 本地模型目录
            <input
              value={settings.ocr.model_dir}
              onChange={(e) => setSettings({ ...settings, ocr: { ...settings.ocr, model_dir: e.target.value } })}
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-mono text-slate-800"
            />
          </label>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label className="text-xs text-slate-500">
            截屏范围
            <select
              value={settings.ocr.capture_mode}
              onChange={(e) =>
                setSettings({ ...settings, ocr: { ...settings.ocr, capture_mode: e.target.value as any } })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            >
              <option value="active_window">当前活跃窗口（推荐）</option>
              <option value="primary_screen">主显示器全屏</option>
            </select>
          </label>
          <label className="text-xs text-slate-500">
            OCR 文本快照保留天数
            <input
              type="number"
              min={1}
              max={365}
              value={settings.ocr.max_ocr_retention_days}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  ocr: { ...settings.ocr, max_ocr_retention_days: Math.max(1, Number(e.target.value) || 30) },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">超过天数的原始 OCR 文本自动清理，时间线摘要不受影响</span>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-6 pt-1 text-xs text-slate-700">
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={settings.ocr.enabled}
              onChange={(e) => setSettings({ ...settings, ocr: { ...settings.ocr, enabled: e.target.checked } })}
              className="accent-emerald-600"
            />
            启用事件驱动屏幕 OCR 读屏
          </label>
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={settings.capture.pause_on_lock}
              onChange={(e) =>
                setSettings({ ...settings, capture: { ...settings.capture, pause_on_lock: e.target.checked } })
              }
              className="accent-emerald-600"
            />
            锁屏自动暂停记录
          </label>
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={settings.capture.autostart}
              onChange={async (e) => {
                const enabled = e.target.checked;
                const res = await apiRequest<{ ok: boolean; error?: string }>('/api/settings/autostart', {
                  method: 'POST',
                  body: JSON.stringify({ enabled }),
                });
                if (res.ok) {
                  setSettings({ ...settings, capture: { ...settings.capture, autostart: enabled } });
                  msg(enabled ? '已开启开机自动启动' : '已取消开机自动启动');
                } else {
                  msg(`设置失败：${res.error}`);
                }
              }}
              className="accent-emerald-600"
            />
            Windows 开机自动启动（最小化到托盘）
          </label>
        </div>
      </div>

      {/* Memory Timeline & Capture Timing Settings */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <Clock className="h-4 w-4 text-emerald-600" /> 记忆时间线时间设置
            </h2>
            <p className="text-[11px] text-slate-400">
              自由调节时间线自动归纳周期、最短活动过滤、OCR 采样节拍、空闲判定与回放速度（保存后即时生效）
            </p>
          </div>
          <span className="rounded-full bg-emerald-50 px-3 py-1 text-[11px] font-medium text-emerald-700 border border-emerald-100">
            当前归纳频率：每 {formatDurationLabel(settings.capture.segment_interval_sec)}
          </span>
        </div>

        {/* Segment interval with quick presets */}
        <div className="rounded-xl border border-slate-100 bg-slate-50/70 p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-slate-700">时间线自动归纳周期</span>
            <div className="flex flex-wrap items-center gap-1.5">
              {SEGMENT_PRESETS.map((p) => {
                const active = settings.capture.segment_interval_sec === p.sec;
                return (
                  <button
                    key={p.sec}
                    type="button"
                    onClick={() =>
                      setSettings({
                        ...settings,
                        capture: { ...settings.capture, segment_interval_sec: p.sec },
                      })
                    }
                    className={`rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
                      active
                        ? 'bg-emerald-600 text-white shadow-sm'
                        : 'border border-slate-200 bg-white text-slate-600 hover:border-emerald-300 hover:text-emerald-700'
                    }`}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <input
              type="number"
              min={30}
              max={3600}
              step={10}
              value={settings.capture.segment_interval_sec}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  capture: {
                    ...settings.capture,
                    segment_interval_sec: Math.max(30, Math.min(3600, Number(e.target.value) || 30)),
                  },
                })
              }
              className="w-28 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-mono text-slate-800"
            />
            <span className="text-xs text-slate-500">
              秒（= {formatDurationLabel(settings.capture.segment_interval_sec)}，可设 30 ~ 3600 秒）
            </span>
          </div>
          <p className="text-[11px] text-slate-400">
            每隔该时长将期间的窗口活动与 OCR 内容自动归纳为 1 条记忆时间线卡片。周期越短记录越细致，周期越长越精炼。
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
          <label className="text-xs text-slate-500">
            最短有效活动时长（秒）
            <input
              type="number"
              min={0}
              max={300}
              value={settings.capture.min_segment_active_sec ?? 12}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  capture: {
                    ...settings.capture,
                    min_segment_active_sec: Math.max(0, Math.min(300, Number(e.target.value) || 0)),
                  },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">低于 N 秒且无 OCR 快照的短暂切换不生成时间线</span>
          </label>
          <label className="text-xs text-slate-500">
            定时 OCR 读屏间隔（秒）
            <input
              type="number"
              min={5}
              max={600}
              value={settings.ocr.capture_interval_sec}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  ocr: {
                    ...settings.ocr,
                    capture_interval_sec: Math.max(5, Math.min(600, Number(e.target.value) || 30)),
                  },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">同一活跃窗口屏幕变化时每 N 秒采样一次</span>
          </label>
          <label className="text-xs text-slate-500">
            切窗停留触发 OCR（秒）
            <input
              type="number"
              min={1}
              max={60}
              value={settings.ocr.window_settle_sec ?? 4}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  ocr: {
                    ...settings.ocr,
                    window_settle_sec: Math.max(1, Math.min(60, Number(e.target.value) || 4)),
                  },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">切换到新窗口稳定停留 N 秒后自动识别</span>
          </label>
          <label className="text-xs text-slate-500">
            空闲 AFK 判定（秒）
            <input
              type="number"
              min={30}
              max={3600}
              value={settings.capture.afk_threshold_sec}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  capture: {
                    ...settings.capture,
                    afk_threshold_sec: Math.max(30, Math.min(3600, Number(e.target.value) || 180)),
                  },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">超过 N 秒无键鼠操作记为空闲并跳过 OCR</span>
          </label>
          <label className="text-xs text-slate-500">
            时间线自动刷新间隔（秒）
            <input
              type="number"
              min={0}
              max={600}
              value={settings.timeline?.auto_refresh_sec ?? 30}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  timeline: {
                    ...(settings.timeline || { replay_interval_ms: 1800, auto_refresh_sec: 30, show_seconds: true }),
                    auto_refresh_sec: Math.max(0, Math.min(600, Number(e.target.value) || 0)),
                  },
                })
              }
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">查看今日时间线时每 N 秒自动拉取新记录（0=关闭）</span>
          </label>
          <label className="text-xs text-slate-500">
            「回放这一天」每条间隔（秒）
            <input
              type="number"
              min={0.5}
              max={10}
              step={0.1}
              value={Number(((settings.timeline?.replay_interval_ms ?? 1800) / 1000).toFixed(1))}
              onChange={(e) => {
                const sec = Math.max(0.5, Math.min(10, Number(e.target.value) || 1.8));
                setSettings({
                  ...settings,
                  timeline: {
                    ...(settings.timeline || { replay_interval_ms: 1800, auto_refresh_sec: 30, show_seconds: true }),
                    replay_interval_ms: Math.round(sec * 1000),
                  },
                });
              }}
              className="mt-1 w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800"
            />
            <span className="mt-1 block text-[10px] text-slate-400">控制时间线回放抽屉的自动播放速度（0.5 ~ 10 秒）</span>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-6 pt-1 text-xs text-slate-700">
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={settings.timeline?.show_seconds ?? true}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  timeline: {
                    ...(settings.timeline || { replay_interval_ms: 1800, auto_refresh_sec: 30, show_seconds: true }),
                    show_seconds: e.target.checked,
                  },
                })
              }
              className="accent-emerald-600"
            />
            记忆时间线时间戳显示到秒（如 14:35:20；取消则显示 14:35）
          </label>
        </div>
      </div>

      {/* Default Export Directory */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
        <h2 className="text-sm font-semibold text-slate-800">默认报告导出目录</h2>
        <div className="flex gap-2">
          <input
            value={settings.default_report_output_dir}
            onChange={(e) => setSettings({ ...settings, default_report_output_dir: e.target.value })}
            className="flex-1 rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
          />
          <button
            onClick={async () => {
              const res = await apiRequest<{ path: string }>('/api/system/pick-folder', {
                method: 'POST',
                body: JSON.stringify({ initial_dir: settings.default_report_output_dir }),
              });
              if (res.path) setSettings({ ...settings, default_report_output_dir: res.path });
            }}
            className="rounded-xl border border-slate-200 px-3.5 py-2 text-xs text-slate-700 hover:bg-slate-50"
          >
            浏览目录
          </button>
          <button
            onClick={() =>
              apiRequest('/api/system/open-folder', {
                method: 'POST',
                body: JSON.stringify({ path: settings.default_report_output_dir }),
              })
            }
            className="inline-flex items-center gap-1 rounded-xl border border-slate-200 px-3.5 py-2 text-xs text-slate-700 hover:bg-slate-50"
          >
            <FolderOpen className="h-3.5 w-3.5" /> 打开
          </button>
        </div>
      </div>
    </div>
  );
};
