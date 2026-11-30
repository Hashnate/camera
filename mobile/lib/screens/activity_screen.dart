import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../format.dart';
import '../session.dart';
import '../theme.dart';
import '../widgets/common.dart';
import '../widgets/shimmer.dart';
import 'activity_employee_screen.dart';

/// Team overview of office-PC activity: everyone ranked by active time, with a live "active now" strip.
/// Tap a person for their detail. Registering PCs stays on the website.
class ActivityScreen extends StatefulWidget {
  const ActivityScreen({super.key});

  @override
  State<ActivityScreen> createState() => _ActivityScreenState();
}

class _ActivityScreenState extends State<ActivityScreen> {
  int _days = 7;
  bool _loading = true;
  String? _error;
  List<ActivityTeamRow>? _rows;
  ActivityLive? _live;
  int _requestId = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  (String, String) get _range {
    final to = toYmd(DateTime.now());
    return (shiftDate(to, -(_days - 1)), to);
  }

  Future<void> _load({bool quiet = false}) async {
    final id = ++_requestId;
    if (!quiet) setState(() => _loading = true);
    final api = SessionScope.read(context).api;
    final (from, to) = _range;
    try {
      final rows = await api.activityTeam(from, to);
      final live = await api.activityLive();
      if (!mounted || id != _requestId) return;
      setState(() {
        _rows = rows;
        _live = live;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted && id == _requestId) setState(() => _error = e.message);
    } finally {
      if (mounted && id == _requestId) setState(() => _loading = false);
    }
  }

  void _setDays(int d) {
    if (d == _days) return;
    setState(() => _days = d);
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final rows = _rows;
    return Scaffold(
      appBar: AppBar(title: const Text('Activity')),
      body: SafeArea(
        top: false,
        child: RefreshIndicator(
          color: C.accent,
          onRefresh: _load,
          child: ListView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
            children: [
              Text('Active keyboard/mouse time on office PCs, cross-checked with the cameras.',
                  style: const TextStyle(fontSize: 13, color: C.muted, height: 1.4)),
              const SizedBox(height: 12),
              _RangeChips(days: _days, onChanged: _setDays),
              const SizedBox(height: 12),
              if (_live != null && _live!.devices.isNotEmpty) ...[
                _LiveStrip(live: _live!),
                const SizedBox(height: 12),
              ],
              if (_error != null)
                ErrorPanel(message: _error!, onRetry: _load)
              else if (_loading && rows == null)
                const _TeamLoading()
              else if (rows == null || rows.isEmpty)
                const Panel(
                  child: EmptyState(
                    icon: Icons.desktop_windows_outlined,
                    title: 'No monitored PCs yet',
                    message: 'Register PCs and install the agent on the website; everyone with a monitored PC shows here.',
                  ),
                )
              else
                for (final r in rows) ...[
                  _TeamCard(row: r),
                  const SizedBox(height: 10),
                ],
            ],
          ),
        ),
      ),
    );
  }
}

class _RangeChips extends StatelessWidget {
  const _RangeChips({required this.days, required this.onChanged});
  final int days;
  final ValueChanged<int> onChanged;

  @override
  Widget build(BuildContext context) {
    Widget chip(int d, String label) {
      final on = d == days;
      return Padding(
        padding: const EdgeInsets.only(right: 8),
        child: ChoiceChip(
          label: Text(label),
          selected: on,
          onSelected: (_) => onChanged(d),
          labelStyle: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: on ? Colors.white : C.text),
        ),
      );
    }

    return Row(children: [chip(7, '7 days'), chip(14, '14 days'), chip(30, '30 days')]);
  }
}

class _LiveStrip extends StatelessWidget {
  const _LiveStrip({required this.live});
  final ActivityLive live;

  @override
  Widget build(BuildContext context) {
    final active = live.devices.where((d) => d.state == 'active').toList();
    final idle = live.devices.where((d) => d.state == 'idle').length;
    return Panel(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            LiveDot(color: active.isEmpty ? C.faint : C.green, pulseKey: live.at),
            const SizedBox(width: 8),
            Text('${active.length} active now',
                style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: C.ink)),
            const Spacer(),
            Text('$idle idle · ${live.devices.length} PCs', style: const TextStyle(fontSize: 12, color: C.muted)),
          ]),
          if (active.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final d in active.take(8))
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    decoration: BoxDecoration(color: C.greenSoft, borderRadius: BorderRadius.circular(99)),
                    child: Text(d.app == null ? d.who : '${d.who} · ${d.app}',
                        style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: C.greenText)),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _TeamCard extends StatelessWidget {
  const _TeamCard({required this.row});
  final ActivityTeamRow row;

  @override
  Widget build(BuildContext context) {
    return Panel(
      padding: const EdgeInsets.fromLTRB(14, 12, 12, 14),
      onTap: () => Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ActivityEmployeeScreen(code: row.employeeCode, name: row.fullName),
      )),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            Avatar(name: row.fullName, id: row.employeeCode, size: 38),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(row.fullName,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: C.ink)),
                Text(row.employeeCode, style: const TextStyle(fontSize: 12, color: C.muted)),
              ]),
            ),
            const SizedBox(width: 8),
            Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
              Text(row.hasData ? fmtMin(row.activeMinutes) : '—',
                  style: const TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.w800,
                      color: C.ink,
                      fontFeatures: [FontFeature.tabularFigures()])),
              const Text('active', style: TextStyle(fontSize: 11, color: C.subtle)),
            ]),
            if (row.activeButAbsent) ...[
              const SizedBox(width: 8),
              const _FlagDot(),
            ],
            const SizedBox(width: 2),
            const Icon(Icons.chevron_right, color: C.faint),
          ]),
          const SizedBox(height: 12),
          Row(children: [
            Expanded(flex: 3, child: UtilBar(pct: row.utilizationPct)),
            const SizedBox(width: 12),
            Text('Productive ${row.productivePct == null ? '—' : '${row.productivePct}%'}',
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: C.muted)),
          ]),
        ],
      ),
    );
  }
}

class _FlagDot extends StatelessWidget {
  const _FlagDot();
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
        decoration: BoxDecoration(color: C.roseSoft, borderRadius: BorderRadius.circular(8)),
        child: const Text('Not seen', style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w700, color: C.roseText)),
      );
}

/// Utilisation (active vs scheduled) as a coloured bar + percent.
class UtilBar extends StatelessWidget {
  const UtilBar({super.key, required this.pct});
  final int? pct;

  @override
  Widget build(BuildContext context) {
    if (pct == null) {
      return const Text('Utilisation —', style: TextStyle(fontSize: 12, color: C.subtle));
    }
    final v = pct!.clamp(0, 100);
    final color = v >= 60 ? C.green : (v >= 30 ? C.accent : C.rose);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(children: [
          const Text('Utilisation', style: TextStyle(fontSize: 11.5, color: C.subtle)),
          const Spacer(),
          Text('$pct%', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: color)),
        ]),
        const SizedBox(height: 4),
        ClipRRect(
          borderRadius: BorderRadius.circular(99),
          child: LinearProgressIndicator(
            value: v / 100,
            minHeight: 6,
            backgroundColor: C.track,
            valueColor: AlwaysStoppedAnimation(color),
          ),
        ),
      ],
    );
  }
}

class _TeamLoading extends StatelessWidget {
  const _TeamLoading();
  @override
  Widget build(BuildContext context) => Shimmer(
        child: Column(
          children: [
            for (var i = 0; i < 5; i++)
              const Padding(
                padding: EdgeInsets.only(bottom: 10),
                child: Bone(height: 92, radius: 20),
              ),
          ],
        ),
      );
}
