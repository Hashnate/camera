import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../format.dart';
import '../session.dart';
import '../theme.dart';
import '../widgets/common.dart';

/// One employee's office-PC activity: a plain-language verdict, key numbers, the active+mouse trend,
/// where the time went (apps + productivity split), and a per-day breakdown. Loaded over the last 7 days.
class ActivityEmployeeScreen extends StatefulWidget {
  const ActivityEmployeeScreen({super.key, required this.code, required this.name});
  final String code;
  final String name;

  @override
  State<ActivityEmployeeScreen> createState() => _ActivityEmployeeScreenState();
}

class _ActivityEmployeeScreenState extends State<ActivityEmployeeScreen> {
  bool _loading = true;
  String? _error;
  ActivitySummary? _summary;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    final api = SessionScope.read(context).api;
    final to = toYmd(DateTime.now());
    final from = shiftDate(to, -6);
    try {
      final s = await api.activitySummary(widget.code, from, to);
      if (!mounted) return;
      setState(() => _summary = s);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = _summary;
    return Scaffold(
      appBar: AppBar(title: Text(widget.name)),
      body: SafeArea(
        top: false,
        child: RefreshIndicator(
          color: C.accent,
          onRefresh: _load,
          child: ListView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
            children: [
              if (_error != null)
                ErrorPanel(message: _error!, onRetry: _load)
              else if (_loading && s == null)
                const Padding(padding: EdgeInsets.only(top: 40), child: Center(child: CircularProgressIndicator()))
              else if (s == null)
                const Panel(
                  child: EmptyState(
                      icon: Icons.desktop_windows_outlined,
                      title: 'No activity yet',
                      message: 'This employee has no PC reporting activity in the last week.'),
                )
              else ...[
                _Verdict(s: s),
                const SizedBox(height: 12),
                _Tiles(s: s),
                const SizedBox(height: 14),
                const SectionTitle('Trend', subtitle: 'Active time and mouse activity (each scaled to its own peak)'),
                Panel(child: _TrendChart(days: s.days)),
                const SizedBox(height: 4),
                const SectionTitle('Where the time went', subtitle: 'By app — names only, never titles or URLs'),
                _Apps(apps: s.apps),
                const SizedBox(height: 12),
                _Productivity(p: s.productivity),
                const SizedBox(height: 4),
                const SectionTitle('Per day'),
                _PerDay(days: s.days),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- verdict

class _Verdict extends StatelessWidget {
  const _Verdict({required this.s});
  final ActivitySummary s;

  @override
  Widget build(BuildContext context) {
    final i = s.insights;
    final util = i.utilizationPct;
    final (bg, fg, headline) = util == null
        ? (C.blueSoft, C.muted, 'Not enough data yet')
        : util >= 60
            ? (C.greenSoft, C.greenText, 'On track')
            : util >= 30
                ? (C.amberSoft, C.amberText, 'Below target')
                : (C.roseSoft, C.roseText, 'Low activity');

    final facts = <String>[
      if (util != null)
        'Active ${fmtMin(i.activeMinutesTotal)} — about $util% of scheduled hours (completed days).'
      else
        'Active ${fmtMin(i.activeMinutesTotal)} in this range.',
      if (i.avgStart != null && i.scheduleStart != null)
        'Usually first active around ${i.avgStart} (shift ${i.scheduleStart}${_late(i.avgStart!, i.scheduleStart!) ? ', tends to start late' : ''}).',
      if (i.peakHour != null) 'Most active around ${i.peakHour.toString().padLeft(2, '0')}:00.',
      if (i.productivePct != null)
        '${i.productivePct}% of app time in work apps${i.distractingMinutes > 0 ? ', ${fmtMin(i.distractingMinutes)} in distracting apps' : ''}.',
      'Seen on camera ${fmtMin(i.seenMinutesTotal)}.',
      if (i.topApps.isNotEmpty) 'Mostly ${i.topApps.join(', ')}.',
      i.flaggedDays > 0 ? '${i.flaggedDays} day(s) flagged — see below.' : 'No evasion flags.',
    ];

    return Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            const Text('Summary', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: C.ink)),
            const Spacer(),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(99)),
              child: Text(headline, style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: fg)),
            ),
          ]),
          const SizedBox(height: 10),
          for (final f in facts)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Padding(
                  padding: EdgeInsets.only(top: 6, right: 8),
                  child: SizedBox(width: 4, height: 4, child: DecoratedBox(decoration: BoxDecoration(color: C.faint, shape: BoxShape.circle))),
                ),
                Expanded(child: Text(f, style: const TextStyle(fontSize: 13, color: C.text, height: 1.4))),
              ]),
            ),
        ],
      ),
    );
  }

  static bool _late(String a, String b) => a.compareTo(b) > 0;
}

class _Tiles extends StatelessWidget {
  const _Tiles({required this.s});
  final ActivitySummary s;

  @override
  Widget build(BuildContext context) {
    final i = s.insights;
    final util = i.utilizationPct;
    final utilColor = util == null ? C.ink : (util >= 60 ? C.greenText : (util >= 30 ? C.amberText : C.roseText));
    return TileGrid(children: [
      StatTile(label: 'Active time', value: fmtMin(i.activeMinutesTotal), icon: Icons.bolt_outlined),
      StatTile(
          label: 'Utilisation',
          value: util == null ? '—' : '$util%',
          valueColor: utilColor,
          icon: Icons.timelapse_outlined),
      StatTile(
          label: 'Productive',
          value: i.productivePct == null ? '—' : '${i.productivePct}%',
          icon: Icons.workspace_premium_outlined),
      StatTile(
          label: 'Days flagged',
          value: '${i.flaggedDays}',
          valueColor: i.flaggedDays > 0 ? C.roseText : C.ink,
          icon: Icons.shield_outlined),
    ]);
  }
}

// ---------------------------------------------------------------- trend

class _TrendChart extends StatelessWidget {
  const _TrendChart({required this.days});
  final List<ActivityDay> days;

  @override
  Widget build(BuildContext context) {
    final noMouse = days.every((d) => d.mouseEvents == 0);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(children: [
          _Legend(color: C.ink, label: 'Active'),
          const SizedBox(width: 14),
          if (!noMouse) _Legend(color: C.accent, label: 'Mouse'),
        ]),
        const SizedBox(height: 10),
        SizedBox(
          height: 110,
          width: double.infinity,
          child: CustomPaint(painter: _TrendPainter(days: days, showMouse: !noMouse)),
        ),
        const SizedBox(height: 6),
        Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          Text(days.isEmpty ? '' : fmtDate(days.first.date, pattern: 'd MMM'),
              style: const TextStyle(fontSize: 11, color: C.subtle)),
          Text(days.isEmpty ? '' : fmtDate(days.last.date, pattern: 'd MMM'),
              style: const TextStyle(fontSize: 11, color: C.subtle)),
        ]),
        if (noMouse) ...[
          const SizedBox(height: 6),
          const Text('Mouse events appear once PCs run the updated agent (v0.2+).',
              style: TextStyle(fontSize: 11.5, color: C.subtle)),
        ],
      ],
    );
  }
}

class _Legend extends StatelessWidget {
  const _Legend({required this.color, required this.label});
  final Color color;
  final String label;
  @override
  Widget build(BuildContext context) => Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 14, height: 3, color: color),
        const SizedBox(width: 6),
        Text(label, style: const TextStyle(fontSize: 12, color: C.muted)),
      ]);
}

class _TrendPainter extends CustomPainter {
  _TrendPainter({required this.days, required this.showMouse});
  final List<ActivityDay> days;
  final bool showMouse;

  @override
  void paint(Canvas canvas, Size size) {
    if (days.isEmpty) return;
    const padT = 8.0, padB = 6.0;
    final h = size.height - padT - padB;
    final n = days.length;
    double xAt(int i) => n <= 1 ? size.width / 2 : i * size.width / (n - 1);
    double yAt(double v, double max) => padT + (1 - (max <= 0 ? 0 : v / max)) * h;

    // baseline
    canvas.drawLine(Offset(0, padT + h), Offset(size.width, padT + h), Paint()..color = C.line..strokeWidth = 1);

    void line(double Function(ActivityDay) sel, Color color) {
      final max = days.map(sel).fold<double>(1, (a, b) => b > a ? b : a);
      final path = Path();
      for (var i = 0; i < n; i++) {
        final o = Offset(xAt(i), yAt(sel(days[i]), max));
        i == 0 ? path.moveTo(o.dx, o.dy) : path.lineTo(o.dx, o.dy);
      }
      canvas.drawPath(path, Paint()..color = color..style = PaintingStyle.stroke..strokeWidth = 2.5..strokeJoin = StrokeJoin.round);
      for (var i = 0; i < n; i++) {
        canvas.drawCircle(Offset(xAt(i), yAt(sel(days[i]), max)), 2.5, Paint()..color = color);
      }
    }

    line((d) => d.activeMinutes, C.ink);
    if (showMouse) line((d) => d.mouseEvents.toDouble(), C.accent);
  }

  @override
  bool shouldRepaint(_TrendPainter old) => old.days != days || old.showMouse != showMouse;
}

// ---------------------------------------------------------------- apps + productivity

Color _catColor(String cat) => switch (cat) {
      'productive' => C.green,
      'distracting' => C.rose,
      _ => C.subtle,
    };

class _Apps extends StatelessWidget {
  const _Apps({required this.apps});
  final List<ActivityApp> apps;

  @override
  Widget build(BuildContext context) {
    if (apps.isEmpty) {
      return const Panel(child: Padding(padding: EdgeInsets.all(8), child: Text('No app activity in this range yet.', style: TextStyle(fontSize: 13, color: C.subtle))));
    }
    final max = apps.map((a) => a.minutes).fold<double>(1, (a, b) => b > a ? b : a);
    return Panel(
      child: Column(
        children: [
          for (final a in apps)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(children: [
                SizedBox(
                  width: 92,
                  child: Text(a.app,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 12.5, color: C.text)),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(5),
                    child: LinearProgressIndicator(
                      value: a.minutes / max,
                      minHeight: 16,
                      backgroundColor: C.track,
                      valueColor: AlwaysStoppedAnimation(_catColor(a.category).withValues(alpha: 0.85)),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                SizedBox(
                  width: 52,
                  child: Text(fmtMin(a.minutes),
                      textAlign: TextAlign.right,
                      style: const TextStyle(
                          fontSize: 12, color: C.muted, fontFeatures: [FontFeature.tabularFigures()])),
                ),
              ]),
            ),
        ],
      ),
    );
  }
}

class _Productivity extends StatelessWidget {
  const _Productivity({required this.p});
  final ActivityProductivity p;

  @override
  Widget build(BuildContext context) {
    final total = p.total;
    if (total <= 0) return const SizedBox.shrink();
    int flex(double m) => (m / total * 1000).round().clamp(0, 1000);
    return Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            const Text('Productivity split', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: C.ink)),
            const Spacer(),
            if (p.productivePct != null)
              Text('${p.productivePct}% productive',
                  style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: C.greenText)),
          ]),
          const SizedBox(height: 4),
          const Text('App-level estimate — we can’t see inside apps (no URLs/titles).',
              style: TextStyle(fontSize: 11.5, color: C.subtle)),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(99),
            child: SizedBox(
              height: 14,
              child: Row(children: [
                Expanded(flex: flex(p.productiveMinutes), child: const ColoredBox(color: C.green)),
                Expanded(flex: flex(p.neutralMinutes), child: const ColoredBox(color: C.faint)),
                Expanded(flex: flex(p.distractingMinutes), child: const ColoredBox(color: C.rose)),
              ]),
            ),
          ),
          const SizedBox(height: 10),
          _legendRow(C.green, 'Productive', p.productiveMinutes),
          _legendRow(C.faint, 'Neutral', p.neutralMinutes),
          _legendRow(C.rose, 'Distracting', p.distractingMinutes),
        ],
      ),
    );
  }

  Widget _legendRow(Color color, String label, double minutes) => Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Row(children: [
          Container(width: 10, height: 10, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(3))),
          const SizedBox(width: 8),
          SizedBox(width: 92, child: Text(label, style: const TextStyle(fontSize: 12.5, color: C.text))),
          Text(fmtMin(minutes),
              style: const TextStyle(fontSize: 12, color: C.muted, fontFeatures: [FontFeature.tabularFigures()])),
        ]),
      );
}

// ---------------------------------------------------------------- per day

class _PerDay extends StatelessWidget {
  const _PerDay({required this.days});
  final List<ActivityDay> days;

  @override
  Widget build(BuildContext context) {
    return Panel(
      padding: EdgeInsets.zero,
      child: Column(
        children: [
          for (var i = 0; i < days.length; i++) ...[
            if (i > 0) const Divider(height: 1, indent: 14, endIndent: 14, color: C.track),
            _dayRow(days[i]),
          ],
        ],
      ),
    );
  }

  Widget _dayRow(ActivityDay d) {
    final flags = <Widget>[
      if (d.activeButAbsent) _chip('Not seen', C.roseSoft, C.roseText),
      if (d.automationSuspected) _chip('Steady', C.amberSoft, C.amberText),
      if (d.shortDay) _chip('Short', C.amberSoft, C.amberText),
    ];
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
      child: Row(children: [
        SizedBox(
          width: 88,
          child: Text(fmtDate(d.date, pattern: 'EEE d MMM'),
              style: const TextStyle(fontSize: 12.5, color: C.text, fontWeight: FontWeight.w600)),
        ),
        Expanded(
          child: d.hasData
              ? Text(
                  'Active ${fmtMin(d.activeMinutes)} · seen ${d.seenMinutes > 0 ? fmtMin(d.seenMinutes) : '—'}',
                  style: const TextStyle(fontSize: 12.5, color: C.muted))
              : Text(d.isWorkingDay ? 'No data' : 'Off',
                  style: const TextStyle(fontSize: 12.5, color: C.faint)),
        ),
        if (flags.isNotEmpty) Wrap(spacing: 4, children: flags),
      ]),
    );
  }

  Widget _chip(String label, Color bg, Color fg) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6)),
        child: Text(label, style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w700, color: fg)),
      );
}
