'use client';

/**
 * Activity: keyboard/mouse active time on office PCs, reported by the WorkSight Activity Agent.
 * Team overview + per-employee drill-down with a plain-language verdict, app/productivity breakdown, hourly
 * heatmap, mouse + active trend, schedule comparison, and the camera cross-check. Content is never collected:
 * only how much of each minute had input, the app name, mouse-event counts, and lock state.
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity as ActivityIcon,
  Check,
  Clock,
  Copy,
  Loader2,
  Monitor,
  Plus,
  ShieldAlert,
  Trash2,
  TriangleAlert,
  Users,
  UserX,
} from 'lucide-react';
import { Header } from '@/components/Header';
import { btn, Card, CardHeader, EmptyState, Skeleton, StatTile, Tag } from '@/components/ui';
import { useShell } from '@/components/shell/ShellContext';
import {
  activityApi, api, ActivityApp, ActivityDay, ActivityDevice, ActivitySummary, LiveBoard, LiveState, TeamRow,
} from '@/lib/api';
import { fmtDate, fmtMin, fmtTime, shiftDate, timeAgo } from '@/lib/format';

type Emp = { id: string; fullName: string; employeeCode: string };
type View = 'team' | 'employee';

const todayStr = () => new Date().toLocaleDateString('en-CA');
const range = (a: number, b: number) => Array.from({ length: Math.max(0, b - a + 1) }, (_, i) => a + i);
const WD = ['', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
function fmtDays(ds: number[]): string {
  if (!ds.length) return '—';
  const s = [...ds].sort((a, b) => a - b);
  const contiguous = s.every((v, i) => i === 0 || v === s[i - 1] + 1);
  return contiguous && s.length > 1 ? `${WD[s[0]]}–${WD[s[s.length - 1]]}` : s.map((d) => WD[d]).join(', ');
}
const pct = (v: number | null) => (v == null ? '—' : `${v}%`);

export default function ActivityPage() {
  const { can } = useShell();
  const canManage = can('setup.manage');

  const [view, setView] = useState<View>('team');
  const [employees, setEmployees] = useState<Emp[]>([]);
  const [code, setCode] = useState('');
  const [from, setFrom] = useState(() => shiftDate(todayStr(), -6));
  const [to, setTo] = useState(() => todayStr());
  const [devices, setDevices] = useState<ActivityDevice[]>([]);

  useEffect(() => {
    api.getEmployees().then((r) => {
      const list: Emp[] = (r.data || [])
        .filter((e: any) => e.employeeCode)
        .map((e: any) => ({ id: e.id, fullName: e.fullName, employeeCode: e.employeeCode }))
        .sort((a: Emp, b: Emp) => a.fullName.localeCompare(b.fullName));
      setEmployees(list);
      if (list.length && !code) setCode(list[0].employeeCode);
    }).catch(() => {});
    reloadDevices();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reloadDevices = useCallback(() => {
    activityApi.devices().then((r) => setDevices(r.data || [])).catch(() => {});
  }, []);

  const openEmployee = (c: string) => { setCode(c); setView('employee'); };

  const tab = (v: View, label: string, Icon: React.ComponentType<{ className?: string }>) => (
    <button
      onClick={() => setView(v)}
      className={`inline-flex items-center gap-1.5 h-8 px-3 rounded-md text-[13px] font-medium transition-colors ${
        view === v ? 'bg-white text-slate-900 shadow-sm ring-1 ring-slate-200' : 'text-slate-500 hover:text-slate-800'
      }`}
    >
      <Icon className="w-4 h-4" /> {label}
    </button>
  );

  return (
    <>
      <Header title="Activity" subtitle="Active keyboard/mouse time on office PCs, cross-checked with the cameras" />
      <main className="flex-1 px-4 sm:px-6 lg:px-8 py-6 space-y-5 max-w-[1440px] w-full mx-auto">
        <LiveNow />

        <Card className="p-3 sm:p-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
              {tab('team', 'Team', Users)}
              {tab('employee', 'Per employee', ActivityIcon)}
            </div>
            <div className="flex-1" />
            {view === 'employee' && (
              <label className="flex flex-col gap-1 min-w-[200px]">
                <span className="text-[12px] font-medium text-slate-500">Employee</span>
                <select value={code} onChange={(e) => setCode(e.target.value)}
                  className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800">
                  {employees.length === 0 && <option value="">No employees</option>}
                  {employees.map((e) => <option key={e.id} value={e.employeeCode}>{e.fullName} ({e.employeeCode})</option>)}
                </select>
              </label>
            )}
            <label className="flex flex-col gap-1">
              <span className="text-[12px] font-medium text-slate-500">From</span>
              <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)}
                className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800" />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[12px] font-medium text-slate-500">To</span>
              <input type="date" value={to} min={from} max={todayStr()} onChange={(e) => setTo(e.target.value)}
                className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800" />
            </label>
          </div>
        </Card>

        {view === 'team'
          ? <TeamView from={from} to={to} onPick={openEmployee} />
          : <EmployeeView code={code} from={from} to={to} />}

        <DeviceSection devices={devices} employees={employees} canManage={canManage} reload={reloadDevices} />
      </main>
    </>
  );
}

// ---------------------------------------------------------------- team overview

function TeamView({ from, to, onPick }: { from: string; to: string; onPick: (code: string) => void }) {
  const [rows, setRows] = useState<TeamRow[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true);
    setError(null);
    activityApi.team(from, to)
      .then((r) => setRows(r.data.employees))
      .catch((e) => { setRows(null); setError(e.message || 'Could not load team activity'); })
      .finally(() => setLoading(false));
  }, [from, to]);

  if (error) return <div className="flex items-center gap-2 rounded-xl bg-rose-50 ring-1 ring-inset ring-rose-100 px-4 py-3 text-[13px] text-rose-700"><TriangleAlert className="w-4 h-4" /> {error}</div>;
  if (loading && !rows) return <Card><div className="p-5 space-y-2"><Skeleton className="h-8" /><Skeleton className="h-8" /><Skeleton className="h-8" /></div></Card>;
  if (!rows || rows.length === 0) return <Card className="py-4"><EmptyState icon={Users} title="No monitored PCs yet" description="Register PCs and install the agent; everyone with a monitored PC shows here, ranked by active time." /></Card>;

  const worked = rows.filter((r) => r.hasData).length;
  const flagged = rows.filter((r) => r.activeButAbsent).length;

  return (
    <>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <StatTile label="Monitored employees" value={rows.length} icon={Users} />
        <StatTile label="Reported activity" value={worked} sub={`of ${rows.length} in this range`} icon={ActivityIcon} />
        <StatTile label="Flagged" value={flagged} sub={flagged ? 'active while not seen' : 'nothing unusual'} icon={ShieldAlert} />
      </div>
      <Card>
        <CardHeader title="Team overview" description="Everyone with a monitored PC, ranked by active time. Click a row to drill in. Utilisation excludes today." />
        <div className="overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-[11.5px] uppercase tracking-wide text-slate-400 border-y border-slate-100">
                <th className="font-medium px-4 sm:px-5 py-2">Employee</th>
                <th className="font-medium px-3 py-2">Active</th>
                <th className="font-medium px-3 py-2">Utilisation</th>
                <th className="font-medium px-3 py-2">Productive</th>
                <th className="font-medium px-3 py-2">Mouse</th>
                <th className="font-medium px-3 py-2">Seen</th>
                <th className="font-medium px-3 py-2">Last active</th>
                <th className="font-medium px-3 py-2">Flag</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.employeeCode} onClick={() => onPick(r.employeeCode)}
                  className="border-b border-slate-50 last:border-0 hover:bg-slate-50/70 cursor-pointer">
                  <td className="px-4 sm:px-5 py-2.5 font-medium text-slate-800 whitespace-nowrap">{r.fullName}<span className="text-slate-400 font-normal"> · {r.employeeCode}</span></td>
                  <td className="px-3 py-2.5 font-medium text-slate-900 whitespace-nowrap">{r.hasData ? fmtMin(r.activeMinutes) : <span className="text-slate-300">no data</span>}</td>
                  <td className="px-3 py-2.5 whitespace-nowrap"><UtilBar v={r.utilizationPct} /></td>
                  <td className="px-3 py-2.5 text-slate-600 whitespace-nowrap">{pct(r.productivePct)}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap tabular-nums">{r.mouseEvents ? r.mouseEvents.toLocaleString() : (r.hasData ? '0' : '—')}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{r.seenMinutes ? fmtMin(r.seenMinutes) : '—'}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{r.lastActiveAt ? timeAgo(r.lastActiveAt) : '—'}</td>
                  <td className="px-3 py-2.5">{r.activeButAbsent ? <Tag tone="rose">Not seen</Tag> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

function UtilBar({ v }: { v: number | null }) {
  if (v == null) return <span className="text-slate-300">—</span>;
  const tone = v >= 60 ? 'bg-emerald-500' : v >= 30 ? 'bg-amber-500' : 'bg-rose-500';
  return (
    <span className="inline-flex items-center gap-2">
      <span className="w-20 h-2 rounded-full bg-slate-100 overflow-hidden"><span className={`block h-full rounded-full ${tone}`} style={{ width: `${Math.min(100, v)}%` }} /></span>
      <span className="text-[12px] tabular-nums text-slate-600 w-9">{v}%</span>
    </span>
  );
}

// ---------------------------------------------------------------- per-employee

function EmployeeView({ code, from, to }: { code: string; from: string; to: string }) {
  const [summary, setSummary] = useState<ActivitySummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!code) return;
    setLoading(true);
    setError(null);
    activityApi.summary(code, from, to)
      .then((r) => setSummary(r.data))
      .catch((e) => { setSummary(null); setError(e.message || 'Could not load activity'); })
      .finally(() => setLoading(false));
  }, [code, from, to]);

  const totals = useMemo(() => {
    const days = summary?.days ?? [];
    const active = days.reduce((s, d) => s + d.activeMinutes, 0);
    const withData = days.filter((d) => d.coveredMinutes > 0).length;
    const flagged = days.filter((d) => d.activeButAbsent || d.automationSuspected || d.shortDay).length;
    return { activeMin: active, avgMin: withData ? active / withData : 0, flagged };
  }, [summary]);

  if (error) return <div className="flex items-center gap-2 rounded-xl bg-rose-50 ring-1 ring-inset ring-rose-100 px-4 py-3 text-[13px] text-rose-700"><TriangleAlert className="w-4 h-4" /> {error}</div>;
  if (loading && !summary) return <div className="grid grid-cols-1 sm:grid-cols-3 gap-3"><Skeleton className="h-24" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>;
  if (!summary) return <Card className="py-4"><EmptyState icon={ActivityIcon} title="No activity yet" description="If this employee's PC has the agent installed, their active time will appear here." /></Card>;

  return (
    <>
      <InsightsSummary s={summary} />
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <StatTile label="Active time" value={fmtMin(totals.activeMin)} sub={`${summary.fullName} · ${summary.from} → ${summary.to}`} icon={ActivityIcon} />
        <StatTile label="Average per active day" value={fmtMin(totals.avgMin)} icon={Monitor} />
        <StatTile label="Days flagged" value={totals.flagged} sub={totals.flagged ? 'Active while not seen, steady input, or short day' : 'Nothing unusual'} icon={ShieldAlert} />
      </div>
      <TrendChart days={summary.days} />
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <AppsCard apps={summary.apps} />
        <ProductivityCard p={summary.productivity} />
      </div>
      <Heatmap days={summary.days} />
      <PerDayTable summary={summary} />
    </>
  );
}

function InsightsSummary({ s }: { s: ActivitySummary }) {
  const i = s.insights;
  const util = i.utilizationPct;
  const tone = util == null ? 'slate' : util >= 60 ? 'emerald' : util >= 30 ? 'amber' : 'rose';
  const headline = util == null ? 'Not enough completed-day data yet' : util >= 60 ? 'On track' : util >= 30 ? 'Below target' : 'Low activity';

  const parts: React.ReactNode[] = [];
  parts.push(util != null
    ? <>Active <strong>{fmtMin(i.activeMinutesTotal)}</strong> — about <strong>{util}%</strong> of scheduled hours (completed days).</>
    : <>Active <strong>{fmtMin(i.activeMinutesTotal)}</strong> in this range.</>);
  if (i.avgStart && i.scheduleStart)
    parts.push(<>Usually first active around <strong>{i.avgStart}</strong> (shift {i.scheduleStart}{i.avgStart > i.scheduleStart ? ', tends to start late' : ''}).</>);
  if (i.peakHour != null) parts.push(<>Most active around <strong>{String(i.peakHour).padStart(2, '0')}:00</strong>.</>);
  if (i.productivePct != null) parts.push(<><strong>{i.productivePct}%</strong> of app time in work apps{i.distractingMinutes > 0 ? <>, {fmtMin(i.distractingMinutes)} in distracting apps</> : ''}.</>);
  parts.push(<>Seen on camera <strong>{fmtMin(i.seenMinutesTotal)}</strong>.</>);
  if (i.topApps.length) parts.push(<>Mostly {i.topApps.join(', ')}.</>);
  parts.push(i.flaggedDays ? <><strong className="text-rose-600">{i.flaggedDays} day(s) flagged</strong> — see below.</> : <>No evasion flags.</>);

  return (
    <Card>
      <CardHeader title="Summary" description="Auto-generated from this range — the conclusions, not just the charts." action={<Tag tone={tone as any}>{headline}</Tag>} />
      <ul className="px-4 sm:px-5 pb-4 grid sm:grid-cols-2 gap-x-6 gap-y-1.5 text-[13px] text-slate-600 list-disc list-inside marker:text-slate-300">
        {parts.map((p, idx) => <li key={idx}>{p}</li>)}
      </ul>
    </Card>
  );
}

// ---------------------------------------------------------------- trend

function TrendChart({ days }: { days: ActivityDay[] }) {
  const n = days.length;
  const w = 720, h = 170, padL = 10, padR = 10, padT = 14, padB = 20;
  const maxA = Math.max(1, ...days.map((d) => d.activeMinutes));
  const maxM = Math.max(1, ...days.map((d) => d.mouseEvents));
  const noMouse = days.every((d) => d.mouseEvents === 0);
  const totalActive = days.reduce((s, d) => s + d.activeMinutes, 0);
  const totalMouse = days.reduce((s, d) => s + d.mouseEvents, 0);
  const x = (idx: number) => (n <= 1 ? w / 2 : padL + (idx * (w - padL - padR)) / (n - 1));
  const y = (v: number, max: number) => padT + (1 - v / max) * (h - padT - padB);
  const path = (sel: (d: ActivityDay) => number, max: number) =>
    days.map((d, idx) => `${idx === 0 ? 'M' : 'L'}${x(idx).toFixed(1)},${y(sel(d), max).toFixed(1)}`).join(' ');
  return (
    <Card>
      <CardHeader title="Trend" description="Active time and mouse activity over the range — each line scaled to its own peak." action={
        <span className="flex items-center gap-3 text-[12px] text-slate-500">
          <span className="inline-flex items-center gap-1.5"><span className="inline-block w-3 h-[2px] bg-blue-500" />Active {fmtMin(totalActive)}</span>
          <span className="inline-flex items-center gap-1.5"><span className="inline-block w-3 h-[2px] bg-violet-500" />Mouse {totalMouse.toLocaleString()}</span>
        </span>
      } />
      <div className="px-4 sm:px-5 pb-4">
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full" style={{ maxHeight: 200 }} role="img" aria-label="Activity trend">
          <line x1={padL} y1={h - padB} x2={w - padR} y2={h - padB} stroke="#e2e8f0" strokeWidth="1" />
          <path d={path((d) => d.activeMinutes, maxA)} fill="none" stroke="#3b82f6" strokeWidth="2.5" />
          {!noMouse && <path d={path((d) => d.mouseEvents, maxM)} fill="none" stroke="#8b5cf6" strokeWidth="2.5" />}
          {days.map((d, idx) => <circle key={d.date} cx={x(idx)} cy={y(d.activeMinutes, maxA)} r="3" fill="#3b82f6" />)}
          {!noMouse && days.map((d, idx) => <circle key={`m${d.date}`} cx={x(idx)} cy={y(d.mouseEvents, maxM)} r="3" fill="#8b5cf6" />)}
        </svg>
        <div className="flex justify-between text-[11px] text-slate-400 mt-1">
          <span>{days[0] ? fmtDate(days[0].date, { day: 'numeric', month: 'short' }) : ''}</span>
          <span>{days[n - 1] ? fmtDate(days[n - 1].date, { day: 'numeric', month: 'short' }) : ''}</span>
        </div>
        {noMouse && <p className="text-[11.5px] text-slate-400 mt-2">Mouse events show once PCs run agent v0.2+ — reinstall the updated <code className="font-mono">worksight-agent.exe</code>. Older data stays 0.</p>}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- apps + productivity

const CAT_BAR: Record<string, string> = { productive: 'bg-emerald-500/80', neutral: 'bg-blue-500/70', distracting: 'bg-rose-500/80' };
const CAT_LABEL: Record<string, string> = { productive: 'Productive', neutral: 'Neutral', distracting: 'Distracting' };

function AppsCard({ apps }: { apps: ActivityApp[] }) {
  const max = Math.max(1, ...apps.map((a) => a.minutes));
  return (
    <Card>
      <CardHeader title="Where the time went" description="Active time by foreground app (names only — never window titles)." />
      <div className="px-4 sm:px-5 pb-4">
        {apps.length === 0 ? <p className="text-[12.5px] text-slate-400 py-4 text-center">No app activity in this range yet.</p> : (
          <div className="space-y-2">
            {apps.map((a) => (
              <div key={a.app} className="flex items-center gap-3">
                <div className="w-28 shrink-0 text-[12.5px] text-slate-700 truncate" title={`${a.app} · ${CAT_LABEL[a.category]}`}>{a.app}</div>
                <div className="flex-1 h-5 rounded bg-slate-100 overflow-hidden"><div className={`h-full rounded ${CAT_BAR[a.category]}`} style={{ width: `${(a.minutes / max) * 100}%` }} /></div>
                <div className="w-16 shrink-0 text-right text-[12px] tabular-nums text-slate-500">{fmtMin(a.minutes)}</div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Card>
  );
}

function ProductivityCard({ p }: { p: ActivitySummary['productivity'] }) {
  const total = p.productiveMinutes + p.neutralMinutes + p.distractingMinutes;
  const seg = (m: number) => (total > 0 ? (m / total) * 100 : 0);
  return (
    <Card>
      <CardHeader title="Productivity split" description="App time by category. App-level estimate — we can't see inside apps (no URLs/titles)." action={p.productivePct != null ? <Tag tone="emerald">{p.productivePct}% productive</Tag> : undefined} />
      <div className="px-4 sm:px-5 pb-4">
        {total <= 0 ? <p className="text-[12.5px] text-slate-400 py-4 text-center">No app activity yet.</p> : (
          <>
            <div className="flex h-4 rounded-full overflow-hidden ring-1 ring-inset ring-slate-100">
              <div className="bg-emerald-500" style={{ width: `${seg(p.productiveMinutes)}%` }} />
              <div className="bg-slate-300" style={{ width: `${seg(p.neutralMinutes)}%` }} />
              <div className="bg-rose-500" style={{ width: `${seg(p.distractingMinutes)}%` }} />
            </div>
            <div className="mt-3 space-y-1.5 text-[12.5px]">
              <Row color="bg-emerald-500" label="Productive" m={p.productiveMinutes} note="IDEs, Office, mail, terminals…" />
              <Row color="bg-slate-300" label="Neutral" m={p.neutralMinutes} note="browsers & unknown apps" />
              <Row color="bg-rose-500" label="Distracting" m={p.distractingMinutes} note="games, streaming, chat…" />
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

function Row({ color, label, m, note }: { color: string; label: string; m: number; note: string }) {
  return (
    <div className="flex items-center gap-2">
      <span className={`w-2.5 h-2.5 rounded-sm ${color}`} />
      <span className="text-slate-700 font-medium w-20">{label}</span>
      <span className="text-slate-500 tabular-nums w-16">{fmtMin(m)}</span>
      <span className="text-slate-400 text-[11.5px] truncate">{note}</span>
    </div>
  );
}

// ---------------------------------------------------------------- hourly heatmap

const LEVEL_BG = ['bg-slate-100', 'bg-emerald-100', 'bg-emerald-300', 'bg-emerald-500', 'bg-emerald-600'];
function level(min: number): number { return min <= 0 ? 0 : min < 10 ? 1 : min < 25 ? 2 : min < 40 ? 3 : 4; }

function Heatmap({ days }: { days: ActivityDay[] }) {
  const active = days.flatMap((d) => d.hourly.map((v, h) => (v > 0 ? h : -1)).filter((h) => h >= 0));
  const minH = active.length ? Math.max(0, Math.min(...active) - 1) : 8;
  const maxH = active.length ? Math.min(23, Math.max(...active) + 1) : 18;
  const hours = range(minH, maxH);
  const any = days.some((d) => d.coveredMinutes > 0);
  return (
    <Card>
      <CardHeader title="When they were active" description="Active minutes per hour. Darker = more input." />
      <div className="px-4 sm:px-5 pb-4 overflow-x-auto">
        {!any ? <p className="text-[12.5px] text-slate-400 py-4 text-center">No activity recorded in this range yet.</p> : (
          <div className="inline-block min-w-full">
            <div className="flex items-center gap-1 mb-1 pl-[72px]">
              {hours.map((h) => <div key={h} className="w-5 text-center text-[10px] text-slate-400 tabular-nums">{h % 3 === 0 ? h : ''}</div>)}
            </div>
            {days.map((d) => (
              <div key={d.date} className="flex items-center gap-1 mb-1">
                <div className="w-[68px] shrink-0 text-[11px] text-slate-500 truncate">{fmtDate(d.date, { weekday: 'short', day: 'numeric', month: 'short' })}</div>
                {hours.map((h) => <div key={h} className={`w-5 h-5 rounded-sm ${LEVEL_BG[level(d.hourly[h] || 0)]}`} title={`${fmtDate(d.date, { weekday: 'short', day: 'numeric', month: 'short' })} ${String(h).padStart(2, '0')}:00 — ${fmtMin(d.hourly[h] || 0)} active`} />)}
              </div>
            ))}
            <div className="flex items-center gap-1.5 mt-2 pl-[72px] text-[10.5px] text-slate-400">
              <span>less</span>{LEVEL_BG.map((c, i) => <span key={i} className={`w-4 h-4 rounded-sm ${c}`} />)}<span>more</span>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- per-day table

function PerDayTable({ summary }: { summary: ActivitySummary }) {
  const s = summary.schedule;
  return (
    <Card>
      <CardHeader title="Per day" description="Active = input; Idle = PC on but no input; Seen = minutes the cameras saw them. Flags combine them." action={
        s ? <span className="inline-flex items-center gap-1.5 text-[12px] text-slate-500"><Clock className="w-3.5 h-3.5 text-slate-400" />{s.startTime}–{s.endTime} · {fmtDays(s.workingDays)} · {fmtMin(s.expectedMinutes)}/day</span> : undefined
      } />
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="text-left text-[11.5px] uppercase tracking-wide text-slate-400 border-y border-slate-100">
              <th className="font-medium px-4 sm:px-5 py-2">Date</th>
              <th className="font-medium px-3 py-2">Active</th>
              <th className="font-medium px-3 py-2">Idle</th>
              <th className="font-medium px-3 py-2">Mouse</th>
              <th className="font-medium px-3 py-2">Seen (camera)</th>
              <th className="font-medium px-3 py-2">Expected</th>
              <th className="font-medium px-3 py-2">First–last input</th>
              <th className="font-medium px-3 py-2">Flags</th>
            </tr>
          </thead>
          <tbody>
            {summary.days.map((d) => {
              const hasData = d.coveredMinutes > 0;
              const dash = <span className="text-slate-300">—</span>;
              return (
                <tr key={d.date} className="border-b border-slate-50 last:border-0">
                  <td className="px-4 sm:px-5 py-2.5 text-slate-700 whitespace-nowrap">{fmtDate(d.date)}</td>
                  <td className="px-3 py-2.5 font-medium text-slate-900 whitespace-nowrap">{hasData ? fmtMin(d.activeMinutes) : dash}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{hasData ? fmtMin(d.idleMinutes) : dash}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap tabular-nums">{d.mouseEvents ? d.mouseEvents.toLocaleString() : hasData ? '0' : dash}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{d.seenMinutes ? fmtMin(d.seenMinutes) : dash}</td>
                  <td className="px-3 py-2.5 text-slate-400 whitespace-nowrap">{d.isWorkingDay ? fmtMin(d.expectedMinutes) : <span className="text-slate-300">Off</span>}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{d.firstActiveAt ? `${fmtTime(d.firstActiveAt)} – ${fmtTime(d.lastActiveAt)}` : dash}</td>
                  <td className="px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {d.activeButAbsent && <Tag tone="rose">Active, not seen</Tag>}
                      {d.automationSuspected && <Tag tone="amber">Steady input</Tag>}
                      {d.shortDay && <Tag tone="amber">Short day</Tag>}
                      {hasData && !d.activeButAbsent && !d.automationSuspected && !d.shortDay && <Tag tone="emerald">OK</Tag>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- live "active now"

const LIVE_DOT: Record<LiveState, string> = { active: 'bg-emerald-500', idle: 'bg-amber-400', away: 'bg-slate-400', offline: 'bg-slate-300' };
const LIVE_LABEL: Record<LiveState, string> = { active: 'Active', idle: 'Idle', away: 'Away', offline: 'Offline' };

function LiveNow() {
  const [board, setBoard] = useState<LiveBoard | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => activityApi.live().then((r) => alive && setBoard(r.data)).catch(() => {});
    tick();
    const t = setInterval(tick, 20000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  if (!board || board.devices.length === 0) return null;
  const counts = board.devices.reduce((m, d) => ((m[d.state] = (m[d.state] || 0) + 1), m), {} as Record<string, number>);
  return (
    <Card>
      <CardHeader title="Active now" description="Live across every PC. Updates every 20s." action={
        <span className="text-[12px] text-slate-500">{counts.active || 0} active · {counts.idle || 0} idle · {counts.away || 0} away · {counts.offline || 0} offline</span>
      } />
      <div className="px-4 sm:px-5 pb-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
        {board.devices.map((d) => (
          <div key={d.deviceId} className="flex items-center gap-2.5 rounded-lg ring-1 ring-inset ring-slate-100 px-3 py-2">
            <span className={`w-2 h-2 rounded-full shrink-0 ${LIVE_DOT[d.state]} ${d.state === 'active' ? 'animate-pulse' : ''}`} />
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-medium text-slate-800 truncate">{d.employeeName || d.label}</div>
              <div className="text-[11.5px] text-slate-400 truncate">{LIVE_LABEL[d.state]}{d.state === 'active' && d.app ? ` · ${d.app}` : ''}{d.state === 'offline' && d.lastAt ? ` · ${timeAgo(d.lastAt)}` : ''}</div>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- devices

function DeviceSection({ devices, employees, canManage, reload }: { devices: ActivityDevice[]; employees: Emp[]; canManage: boolean; reload: () => void }) {
  const [showReg, setShowReg] = useState(false);
  return (
    <Card>
      <CardHeader title="Office PCs" description="Each PC runs the WorkSight Activity Agent and signs in with its own token."
        action={canManage ? <button className={btn.primary} onClick={() => setShowReg((v) => !v)}><Plus className="w-4 h-4" /> Register PC</button> : undefined} />
      {canManage && showReg && <RegisterForm employees={employees} onDone={reload} onClose={() => setShowReg(false)} />}
      {devices.length === 0 ? <EmptyState icon={Monitor} title="No PCs registered" description="Register a PC, then install the agent on it with the token shown." /> : (
        <div className="overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-[11.5px] uppercase tracking-wide text-slate-400 border-y border-slate-100">
                <th className="font-medium px-4 sm:px-5 py-2">PC</th><th className="font-medium px-3 py-2">Employee</th><th className="font-medium px-3 py-2">Last seen</th><th className="font-medium px-3 py-2">Notice</th><th className="font-medium px-3 py-2">Status</th>{canManage && <th className="px-3 py-2" />}
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id} className="border-b border-slate-50 last:border-0">
                  <td className="px-4 sm:px-5 py-2.5"><div className="font-medium text-slate-800">{d.label}</div>{d.hostname && <div className="text-[11.5px] text-slate-400">{d.hostname}{d.os ? ` · ${d.os}` : ''}</div>}</td>
                  <td className="px-3 py-2.5 text-slate-600 whitespace-nowrap">{d.employeeName ? `${d.employeeName} (${d.employeeCode})` : <span className="text-slate-300">unassigned</span>}</td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{d.lastSeenAt ? timeAgo(d.lastSeenAt) : 'never'}</td>
                  <td className="px-3 py-2.5">{d.noticeAckAt ? <Tag tone="emerald">Acknowledged</Tag> : <Tag tone="slate">Not recorded</Tag>}</td>
                  <td className="px-3 py-2.5">{d.isActive ? <Tag tone="blue">Active</Tag> : <Tag tone="slate">Removed</Tag>}</td>
                  {canManage && <td className="px-3 py-2.5 text-right">{d.isActive && <RevokeButton device={d} onDone={reload} />}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function RevokeButton({ device, onDone }: { device: ActivityDevice; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <button className="inline-flex items-center gap-1 text-[12.5px] font-medium text-rose-600 hover:text-rose-700 disabled:opacity-50" disabled={busy}
      onClick={async () => {
        if (!confirm(`Remove "${device.label}"? Its agent will stop being accepted until re-registered.`)) return;
        setBusy(true);
        try { await activityApi.revokeDevice(device.id); onDone(); } catch (e: any) { alert(e.message || 'Could not remove'); } finally { setBusy(false); }
      }}>
      {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />} Remove
    </button>
  );
}

function RegisterForm({ employees, onDone, onClose }: { employees: Emp[]; onDone: () => void; onClose: () => void }) {
  const [label, setLabel] = useState('');
  const [empCode, setEmpCode] = useState('');
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function submit() {
    setBusy(true); setErr(null);
    try { const r = await activityApi.registerDevice({ label, employeeCode: empCode || undefined, noticeAck: ack }); setToken(r.data.token); onDone(); }
    catch (e: any) { setErr(e.message || 'Could not register'); } finally { setBusy(false); }
  }

  if (token) {
    return (
      <div className="mx-4 sm:mx-5 mb-4 rounded-xl ring-1 ring-inset ring-amber-200 bg-amber-50 p-4">
        <p className="text-[13px] font-medium text-amber-900">Device token — shown once</p>
        <p className="text-[12px] text-amber-800 mt-0.5">Paste it into that PC&apos;s agent (or the installer). You can&apos;t see it again; if lost, remove the PC and register it afresh.</p>
        <div className="mt-2.5 flex items-center gap-2">
          <code className="flex-1 min-w-0 truncate font-mono text-[12.5px] bg-white rounded-lg ring-1 ring-inset ring-amber-200 px-3 py-2">{token}</code>
          <button className={btn.secondary} onClick={() => { navigator.clipboard?.writeText(token).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }); }}>
            {copied ? <Check className="w-4 h-4 text-emerald-600" /> : <Copy className="w-4 h-4" />}{copied ? 'Copied' : 'Copy'}
          </button>
        </div>
        <div className="mt-3"><button className={btn.ghost} onClick={() => { setToken(null); setLabel(''); setEmpCode(''); setAck(false); onClose(); }}>Done</button></div>
      </div>
    );
  }

  return (
    <div className="mx-4 sm:mx-5 mb-4 rounded-xl ring-1 ring-inset ring-slate-200 bg-slate-50/60 p-4 space-y-3">
      {err && <div className="text-[12.5px] text-rose-700">{err}</div>}
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 flex-1 min-w-[180px]"><span className="text-[12px] font-medium text-slate-500">PC label</span>
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Reception PC" className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px]" /></label>
        <label className="flex flex-col gap-1 flex-1 min-w-[180px]"><span className="text-[12px] font-medium text-slate-500">Used by</span>
          <select value={empCode} onChange={(e) => setEmpCode(e.target.value)} className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px]">
            <option value="">Unassigned</option>{employees.map((e) => <option key={e.id} value={e.employeeCode}>{e.fullName} ({e.employeeCode})</option>)}
          </select></label>
      </div>
      <label className="flex items-start gap-2 text-[12.5px] text-slate-600">
        <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5" />
        <span className="flex items-center gap-1"><UserX className="w-3.5 h-3.5 text-slate-400" />The employee has acknowledged the monitoring notice (recorded for the audit trail)</span>
      </label>
      <div className="flex items-center gap-2">
        <button className={btn.primary} onClick={submit} disabled={busy || !label.trim()}>{busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />} Register</button>
        <button className={btn.ghost} onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}
