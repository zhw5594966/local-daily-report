import React, { useEffect, useState } from 'react';
import { ShieldCheck, Plus, Trash2, AlertTriangle } from 'lucide-react';
import { apiRequest } from '../api/client';
import type { PrivacyRule } from '../types';

const RULE_LABELS: Record<PrivacyRule['rule_type'], string> = {
  app_blacklist: '应用黑名单（跳过截屏与记录）',
  title_regex: '窗口标题正则黑名单',
  text_redact: '敏感词正则脱敏',
  text_replace: '固定文本替换',
};

export const PrivacyPage: React.FC = () => {
  const [rules, setRules] = useState<PrivacyRule[]>([]);
  const [ruleType, setRuleType] = useState<PrivacyRule['rule_type']>('app_blacklist');
  const [pattern, setPattern] = useState('');
  const [replacement, setReplacement] = useState('[已脱敏]');
  const [purgeScope, setPurgeScope] = useState<'ocr' | 'segments' | 'events' | 'memories' | 'all'>('ocr');
  const [purgeStart, setPurgeStart] = useState('');
  const [purgeEnd, setPurgeEnd] = useState('');
  const [toast, setToast] = useState('');

  const load = async () => {
    const res = await apiRequest<{ items: PrivacyRule[] }>('/api/privacy/rules');
    setRules(res.items);
  };

  useEffect(() => {
    load();
  }, []);

  const msg = (m: string) => {
    setToast(m);
    setTimeout(() => setToast(''), 3500);
  };

  const handleAdd = async () => {
    if (!pattern.trim()) return;
    await apiRequest('/api/privacy/rules', {
      method: 'POST',
      body: JSON.stringify({ rule_type: ruleType, pattern: pattern.trim(), replacement }),
    });
    setPattern('');
    await load();
    msg('隐私规则已添加');
  };

  const handlePurge = async () => {
    if (!confirm('确认清理所选本地数据？此操作不可撤销。')) return;
    const res = await apiRequest<{ deleted: Record<string, number> }>('/api/privacy/purge', {
      method: 'POST',
      body: JSON.stringify({ scope: purgeScope, start_date: purgeStart, end_date: purgeEnd }),
    });
    msg(`清理完成：${JSON.stringify(res.deleted)}`);
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-lg font-bold text-slate-900">隐私保护</h1>
        <p className="text-xs text-slate-500">管理截屏黑名单、敏感词自动脱敏规则与本地数据清理</p>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 text-xs text-emerald-900">
        <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600" />
        <div>
          <div className="font-semibold">本地内存阅后即焚已强制开启</div>
          <p className="mt-1 text-emerald-800/80">
            桌面截图仅通过 Win32 GDI 抓取到内存，通过管道直送本地 <code>D:\indra-ocr-tool</code> 离线识别后立即销毁，全程不保存截图文件、不录制视频、不向第三方上传图像。
          </p>
        </div>
      </div>

      {toast && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">{toast}</div>
      )}

      {/* Add Rule */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-4">
        <h2 className="text-sm font-semibold text-slate-800">黑名单与敏感词脱敏规则</h2>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={ruleType}
            onChange={(e) => setRuleType(e.target.value as any)}
            className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
          >
            {Object.entries(RULE_LABELS).map(([k, v]) => (
              <option key={k} value={k}>{v}</option>
            ))}
          </select>
          <input
            value={pattern}
            onChange={(e) => setPattern(e.target.value)}
            placeholder={ruleType === 'app_blacklist' ? '进程名，如 wechat.exe' : '关键词或正则表达式'}
            className="min-w-[200px] flex-1 rounded-xl border border-slate-200 px-3 py-2 text-xs font-mono"
          />
          {(ruleType === 'text_redact' || ruleType === 'text_replace') && (
            <input
              value={replacement}
              onChange={(e) => setReplacement(e.target.value)}
              placeholder="替换为"
              className="w-36 rounded-xl border border-slate-200 px-3 py-2 text-xs"
            />
          )}
          <button
            onClick={handleAdd}
            className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-700"
          >
            <Plus className="h-3.5 w-3.5" /> 添加规则
          </button>
        </div>

        <div className="space-y-2">
          {rules.map((r) => (
            <div
              key={r.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200/70 bg-slate-50/50 px-3.5 py-2.5 text-xs"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-white px-2 py-0.5 font-medium text-slate-600 border border-slate-200">
                  {RULE_LABELS[r.rule_type] || r.rule_type}
                </span>
                <code className="rounded bg-slate-100 px-2 py-0.5 text-slate-800">{r.pattern}</code>
                {r.replacement && (r.rule_type === 'text_redact' || r.rule_type === 'text_replace') && (
                  <span className="text-slate-400">→ {r.replacement}</span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={Boolean(r.enabled)}
                  onChange={async (e) => {
                    await apiRequest(`/api/privacy/rules/${r.id}`, {
                      method: 'PATCH',
                      body: JSON.stringify({ enabled: e.target.checked }),
                    });
                    load();
                  }}
                  className="accent-emerald-600"
                />
                <button
                  onClick={async () => {
                    await apiRequest(`/api/privacy/rules/${r.id}`, { method: 'DELETE' });
                    load();
                  }}
                  className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Data Purge */}
      <div className="rounded-2xl border border-red-200/70 bg-white p-5 shadow-sm space-y-3">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-red-700">
          <AlertTriangle className="h-4 w-4" /> 本地数据清理
        </h2>
        <p className="text-xs text-slate-500">留空起止日期表示清理该范围的全部历史数据。</p>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={purgeScope}
            onChange={(e) => setPurgeScope(e.target.value as any)}
            className="rounded-xl border border-slate-200 px-3 py-2"
          >
            <option value="ocr">仅清理原始 OCR 文本快照</option>
            <option value="segments">仅清理记忆时间线摘要</option>
            <option value="events">仅清理应用时长事件</option>
            <option value="memories">仅清理长期记忆库 (L1/L2/L3/画像)</option>
            <option value="all">清理全部采集记录与记忆（保留设置与报告）</option>
          </select>
          <input
            type="date"
            value={purgeStart}
            onChange={(e) => setPurgeStart(e.target.value)}
            className="rounded-xl border border-slate-200 px-3 py-1.5"
          />
          <span>至</span>
          <input
            type="date"
            value={purgeEnd}
            onChange={(e) => setPurgeEnd(e.target.value)}
            className="rounded-xl border border-slate-200 px-3 py-1.5"
          />
          <button
            onClick={handlePurge}
            className="rounded-xl bg-red-600 px-4 py-2 font-medium text-white hover:bg-red-700"
          >
            执行清理
          </button>
        </div>
      </div>
    </div>
  );
};
