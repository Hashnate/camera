'use client';

/**
 * Activity: keyboard/mouse active time on office PCs, reported by the WorkSight Activity Agent.
 * Shows active vs idle per day and cross-checks it with the cameras ("active but not seen" catches a wedged
 * spacebar / mouse jiggler, which can fake input but can't put a face at the desk). Content is never collected:
 * only how much of each minute had input, the foreground app name, and whether the screen was locked.
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity as ActivityIcon,
  Check,
  Copy,
  Loader2,
  Monitor,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  TriangleAlert,
  UserX,
} from 'lucide-react';
import { Header } from '@/components/Header';
import { btn, Card, CardHeader, EmptyState, Skeleton, StatTile, Tag } from '@/components/ui';
import { useShell } from '@/components/shell/ShellContext';
import { activityApi, api, ActivityDevice, ActivitySummary } from '@/lib/api';
import { fmtDate, fmtMin, fmtTime, shiftDate, timeAgo } from '@/lib/format';

type Emp = { id: string; fullName: string; employeeCode: string };

function todayStr() {
  return new Date().toLocaleDateString('en-CA'); // YYYY-MM-DD in the viewer's (office) timezone
}

export default function ActivityPage() {
  const { can } = useShell();
  const canManage = can('setup.manage');

  const [employees, setEmployees] = useState<Emp[]>([]);
  const [code, setCode] = useState('');
  const [from, setFrom] = useState(() => shiftDate(todayStr(), -6));
  const [to, setTo] = useState(() => todayStr());

  const [summary, setSummary] = useState<ActivitySummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [devices, setDevices] = useState<ActivityDevice[]>([]);

  useEffect(() => {
    api
      .getEmployees()
      .then((r) => {
        const list: Emp[] = (r.data || [])
          .filter((e: any) => e.employeeCode)
          .map((e: any) => ({ id: e.id, fullName: e.fullName, employeeCode: e.employeeCode }))
          .sort((a: Emp, b: Emp) => a.fullName.localeCompare(b.fullName));
        setEmployees(list);
        if (list.length && !code) setCode(list[0].employeeCode);
      })
      .catch(() => {});
    reloadDevices();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reloadDevices = useCallback(() => {
    activityApi
      .devices()
      .then((r) => setDevices(r.data || []))
      .catch(() => {});
  }, []);

  const loadSummary = useCallback(() => {
    if (!code) return;
    setLoading(true);
    setError(null);
    activityApi
      .summary(code, from, to)
      .then((r) => setSummary(r.data))
      .catch((e) => {
        setSummary(null);
        setError(e.message || 'Could not load activity');
      })
      .finally(() => setLoading(false));
  }, [code, from, to]);

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  const totals = useMemo(() => {
    const days = summary?.days ?? [];
    const active = days.reduce((s, d) => s + d.activeMinutes, 0);
    const withData = days.filter((d) => d.coveredMinutes > 0).length;
    const flagged = days.filter((d) => d.activeButAbsent || d.automationSuspected).length;
    return {
      activeMin: active,
      avgMin: withData ? active / withData : 0,
      flagged,
    };
  }, [summary]);

  return (
    <>
      <Header title="Activity" subtitle="Active keyboard/mouse time on office PCs, cross-checked with the cameras" />
      <main className="flex-1 px-4 sm:px-6 lg:px-8 py-6 space-y-5 max-w-[1440px] w-full mx-auto">
        {/* What this is */}
        <div className="flex items-start gap-2.5 rounded-xl bg-blue-50/70 ring-1 ring-inset ring-blue-100 px-4 py-3 text-[12.5px] text-slate-600">
          <ActivityIcon className="w-4 h-4 text-blue-500 shrink-0 mt-0.5" />
          <p>
            Shows how much of each minute had keyboard or mouse input — <strong>not what was typed</strong>. Pair it
            with the camera: input <em>and</em> seen at the desk means genuinely working; a lot of input while the
            camera barely saw the person (a wedged spacebar or jiggler) is flagged below.
          </p>
        </div>

        {/* Controls */}
        <Card className="p-4 sm:p-5">
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 min-w-[200px] flex-1">
              <span className="text-[12px] font-medium text-slate-500">Employee</span>
              <select
                value={code}
                onChange={(e) => setCode(e.target.value)}
                className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800"
              >
                {employees.length === 0 && <option value="">No employees</option>}
                {employees.map((e) => (
                  <option key={e.id} value={e.employeeCode}>
                    {e.fullName} ({e.employeeCode})
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[12px] font-medium text-slate-500">From</span>
              <input
                type="date"
                value={from}
                max={to}
                onChange={(e) => setFrom(e.target.value)}
                className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[12px] font-medium text-slate-500">To</span>
              <input
                type="date"
                value={to}
                min={from}
                max={todayStr()}
                onChange={(e) => setTo(e.target.value)}
                className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px] text-slate-800"
              />
            </label>
            <button className={btn.secondary} onClick={loadSummary} disabled={loading}>
              {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
              Refresh
            </button>
          </div>
        </Card>

        {/* Summary */}
        {error && (
          <div className="flex items-center gap-2 rounded-xl bg-rose-50 ring-1 ring-inset ring-rose-100 px-4 py-3 text-[13px] text-rose-700">
            <TriangleAlert className="w-4 h-4 shrink-0" /> {error}
          </div>
        )}

        {loading && !summary ? (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
          </div>
        ) : summary ? (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <StatTile label="Active time" value={fmtMin(totals.activeMin)} sub={`${summary.fullName} · ${summary.from} → ${summary.to}`} icon={ActivityIcon} />
              <StatTile label="Average per active day" value={fmtMin(totals.avgMin)} icon={Monitor} />
              <StatTile
                label="Days flagged"
                value={totals.flagged}
                sub={totals.flagged ? 'Active while not seen, or suspiciously steady' : 'Nothing unusual'}
                icon={ShieldAlert}
              />
            </div>

            <Card>
              <CardHeader title="Per day" description="Active = input; Seen = minutes the cameras saw them. Flags combine the two." />
              <div className="overflow-x-auto">
                <table className="w-full text-[13px]">
                  <thead>
                    <tr className="text-left text-[11.5px] uppercase tracking-wide text-slate-400 border-y border-slate-100">
                      <th className="font-medium px-4 sm:px-5 py-2">Date</th>
                      <th className="font-medium px-3 py-2">Active</th>
                      <th className="font-medium px-3 py-2">Reported</th>
                      <th className="font-medium px-3 py-2">Seen (camera)</th>
                      <th className="font-medium px-3 py-2">First–last input</th>
                      <th className="font-medium px-3 py-2">Flags</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.days.map((d) => {
                      const hasData = d.coveredMinutes > 0;
                      return (
                        <tr key={d.date} className="border-b border-slate-50 last:border-0">
                          <td className="px-4 sm:px-5 py-2.5 text-slate-700 whitespace-nowrap">{fmtDate(d.date)}</td>
                          <td className="px-3 py-2.5 font-medium text-slate-900 whitespace-nowrap">
                            {hasData ? fmtMin(d.activeMinutes) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">
                            {hasData ? fmtMin(d.coveredMinutes) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">
                            {d.seenMinutes ? fmtMin(d.seenMinutes) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">
                            {d.firstActiveAt ? `${fmtTime(d.firstActiveAt)} – ${fmtTime(d.lastActiveAt)}` : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="px-3 py-2.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {d.activeButAbsent && <Tag tone="rose">Active, not seen</Tag>}
                              {d.automationSuspected && <Tag tone="amber">Steady input</Tag>}
                              {hasData && !d.activeButAbsent && !d.automationSuspected && <Tag tone="emerald">OK</Tag>}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="px-4 sm:px-5 py-3 text-[11.5px] text-slate-400 border-t border-slate-100">
                <strong className="text-rose-600">Active, not seen</strong>: input recorded while the camera barely
                saw the person — the strong sign of a faked-input trick. <strong className="text-amber-700">Steady
                input</strong>: an unusually long, flat run in one app with the screen never locked — a soft hint,
                not proof (a long data-entry session can look the same).
              </p>
            </Card>
          </>
        ) : (
          !loading && (
            <Card className="py-4">
              <EmptyState icon={ActivityIcon} title="No activity yet" description="Pick an employee and date range. If a PC has the agent installed, its active time will appear here." />
            </Card>
          )
        )}

        {/* Devices */}
        <DeviceSection devices={devices} employees={employees} canManage={canManage} reload={reloadDevices} />
      </main>
    </>
  );
}

// ---------------------------------------------------------------- devices

function DeviceSection({
  devices,
  employees,
  canManage,
  reload,
}: {
  devices: ActivityDevice[];
  employees: Emp[];
  canManage: boolean;
  reload: () => void;
}) {
  const [showReg, setShowReg] = useState(false);

  return (
    <Card>
      <CardHeader
        title="Office PCs"
        description="Each PC runs the WorkSight Activity Agent and signs in with its own token."
        action={
          canManage ? (
            <button className={btn.primary} onClick={() => setShowReg((v) => !v)}>
              <Plus className="w-4 h-4" /> Register PC
            </button>
          ) : undefined
        }
      />

      {canManage && showReg && <RegisterForm employees={employees} onDone={reload} onClose={() => setShowReg(false)} />}

      {devices.length === 0 ? (
        <EmptyState icon={Monitor} title="No PCs registered" description="Register a PC, then install the agent on it with the token shown." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-[11.5px] uppercase tracking-wide text-slate-400 border-y border-slate-100">
                <th className="font-medium px-4 sm:px-5 py-2">PC</th>
                <th className="font-medium px-3 py-2">Employee</th>
                <th className="font-medium px-3 py-2">Last seen</th>
                <th className="font-medium px-3 py-2">Notice</th>
                <th className="font-medium px-3 py-2">Status</th>
                {canManage && <th className="px-3 py-2" />}
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id} className="border-b border-slate-50 last:border-0">
                  <td className="px-4 sm:px-5 py-2.5">
                    <div className="font-medium text-slate-800">{d.label}</div>
                    {d.hostname && <div className="text-[11.5px] text-slate-400">{d.hostname}{d.os ? ` · ${d.os}` : ''}</div>}
                  </td>
                  <td className="px-3 py-2.5 text-slate-600 whitespace-nowrap">
                    {d.employeeName ? `${d.employeeName} (${d.employeeCode})` : <span className="text-slate-300">unassigned</span>}
                  </td>
                  <td className="px-3 py-2.5 text-slate-500 whitespace-nowrap">{d.lastSeenAt ? timeAgo(d.lastSeenAt) : 'never'}</td>
                  <td className="px-3 py-2.5">
                    {d.noticeAckAt ? <Tag tone="emerald">Acknowledged</Tag> : <Tag tone="slate">Not recorded</Tag>}
                  </td>
                  <td className="px-3 py-2.5">{d.isActive ? <Tag tone="blue">Active</Tag> : <Tag tone="slate">Removed</Tag>}</td>
                  {canManage && (
                    <td className="px-3 py-2.5 text-right">
                      {d.isActive && <RevokeButton device={d} onDone={reload} />}
                    </td>
                  )}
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
    <button
      className="inline-flex items-center gap-1 text-[12.5px] font-medium text-rose-600 hover:text-rose-700 disabled:opacity-50"
      disabled={busy}
      onClick={async () => {
        if (!confirm(`Remove "${device.label}"? Its agent will stop being accepted until re-registered.`)) return;
        setBusy(true);
        try {
          await activityApi.revokeDevice(device.id);
          onDone();
        } catch (e: any) {
          alert(e.message || 'Could not remove');
        } finally {
          setBusy(false);
        }
      }}
    >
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
    setBusy(true);
    setErr(null);
    try {
      const r = await activityApi.registerDevice({ label, employeeCode: empCode || undefined, noticeAck: ack });
      setToken(r.data.token);
      onDone();
    } catch (e: any) {
      setErr(e.message || 'Could not register');
    } finally {
      setBusy(false);
    }
  }

  if (token) {
    return (
      <div className="mx-4 sm:mx-5 mb-4 rounded-xl ring-1 ring-inset ring-amber-200 bg-amber-50 p-4">
        <p className="text-[13px] font-medium text-amber-900">Device token — shown once</p>
        <p className="text-[12px] text-amber-800 mt-0.5">
          Copy it into that PC&apos;s <code className="font-mono">worksight-agent.ini</code> now. You can&apos;t see it again; if lost, remove the PC and register it afresh.
        </p>
        <div className="mt-2.5 flex items-center gap-2">
          <code className="flex-1 min-w-0 truncate font-mono text-[12.5px] bg-white rounded-lg ring-1 ring-inset ring-amber-200 px-3 py-2">{token}</code>
          <button
            className={btn.secondary}
            onClick={() => {
              navigator.clipboard?.writeText(token).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
              });
            }}
          >
            {copied ? <Check className="w-4 h-4 text-emerald-600" /> : <Copy className="w-4 h-4" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
        <div className="mt-3">
          <button
            className={btn.ghost}
            onClick={() => {
              setToken(null);
              setLabel('');
              setEmpCode('');
              setAck(false);
              onClose();
            }}
          >
            Done
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-4 sm:mx-5 mb-4 rounded-xl ring-1 ring-inset ring-slate-200 bg-slate-50/60 p-4 space-y-3">
      {err && <div className="text-[12.5px] text-rose-700">{err}</div>}
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 flex-1 min-w-[180px]">
          <span className="text-[12px] font-medium text-slate-500">PC label</span>
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="e.g. Reception PC"
            className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px]"
          />
        </label>
        <label className="flex flex-col gap-1 flex-1 min-w-[180px]">
          <span className="text-[12px] font-medium text-slate-500">Used by</span>
          <select
            value={empCode}
            onChange={(e) => setEmpCode(e.target.value)}
            className="h-9 px-3 rounded-lg bg-white ring-1 ring-inset ring-slate-200 text-[13px]"
          >
            <option value="">Unassigned</option>
            {employees.map((e) => (
              <option key={e.id} value={e.employeeCode}>
                {e.fullName} ({e.employeeCode})
              </option>
            ))}
          </select>
        </label>
      </div>
      <label className="flex items-start gap-2 text-[12.5px] text-slate-600">
        <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5" />
        <span className="flex items-center gap-1">
          <UserX className="w-3.5 h-3.5 text-slate-400" />
          The employee has acknowledged the monitoring notice (recorded for the audit trail)
        </span>
      </label>
      <div className="flex items-center gap-2">
        <button className={btn.primary} onClick={submit} disabled={busy || !label.trim()}>
          {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />} Register
        </button>
        <button className={btn.ghost} onClick={onClose}>
          Cancel
        </button>
      </div>
    </div>
  );
}
