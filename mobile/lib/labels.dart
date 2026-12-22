// Wording shared with the web dashboard (web/app.js), plus small formatters.

const causes = {
  'cpu_runaway': 'Runaway CPU process',
  'memory_leak': 'Memory leak / exhaustion',
  'disk_bottleneck': 'Disk bottleneck',
  'resource_leak': 'Handle / thread leak',
  'app_crash': 'Application crashes',
  'normal_heavy': 'Legitimate heavy workload',
  'suspicious': 'Suspicious activity',
  'normal': 'No known fault pattern',
  'suspicious_upload': 'Suspicious upload (data leaving the PC)',
  'network_scan': 'Network scan / worm-like',
  'network_flood': 'Packet flood from the network',
};

const kinds = {
  'predicted': 'Slowdown predicted',
  'slowdown': 'Slowdown',
  'exhaustion': 'Memory exhaustion',
  'failure': 'Failures',
  'suspicious': 'Suspicious activity',
  'network': 'Unusual network activity',
};

const actions = {
  'suspend': 'Suspend (pause) the process',
  'lower_priority': 'Lower its priority',
  'resume': 'Resume a suspended process',
  'terminate': 'End the process',
  'close_tab': 'Close the browser tab',
  'discard_tab': 'Discard the tab (frees its memory, stays in the tab bar)',
};
const tabActions = ['close_tab', 'discard_tab'];

const resources = {
  'cpu': 'High CPU use',
  'memory': 'High memory use',
  'disk': 'Heavy disk use',
  'network': 'Heavy network use',
};

typedef Json = Map<String, dynamic>;

Json asMap(dynamic v) => v is Map ? v.cast<String, dynamic>() : <String, dynamic>{};
List<dynamic> asList(dynamic v) => v is List ? v : const [];
double? asNum(dynamic v) => v is num ? v.toDouble() : null;

String kindText(String? k) => kinds[k] ?? k ?? 'Incident';

/// Plain program name (agent 0.8.1+): "Google Chrome" instead of chrome.exe.
String progName(Json p) => '${p['display_name'] ?? p['name'] ?? '?'}';

/// What the program is, in a few words ("Web browser", "Antivirus built into Windows"), or ''.
String about(Json p) => '${p['about'] ?? ''}';

/// The file name when it differs from the plain name, else ''.
String exeName(Json p) {
  final d = p['display_name'] as String?, n = '${p['name'] ?? ''}';
  if (d == null || d.toLowerCase() == n.toLowerCase().replaceAll(RegExp(r'\.exe$'), '')) return '';
  return n;
}

/// False for programs WinSight may not change: part of Windows or services with admin rights.
bool canAct(Json p) => p['can_act'] != false;

String lockLabel(Json p) => p['category'] == 'windows' ? 'Windows' : 'Admin only';

const adminNote =
    'Some programs are part of Windows or background services with administrator (SYSTEM) rights. '
    'WinSight runs without administrator rights on purpose, so it cannot pause or end them; it only reports them.';

String mem(dynamic mb) {
  if (mb is! num) return '-';
  return mb >= 1024 ? '${(mb / 1024).toStringAsFixed(1)} GB' : '${mb.round()} MB';
}

String consumerLabel(Json c) {
  final tab = asMap(c['tab']);
  if (tab['label'] != null) return '${tab['label']} in ${c['name']}';
  final services = asList(c['services']);
  final count = (c['count'] as num?) ?? 1;
  return '${c['name']}${services.isNotEmpty ? ' (${services.first})' : ''}${count > 1 ? ' ×$count' : ''}';
}

/// What caused an incident: the diagnosis or, for "normal" (no known fault pattern),
/// the bottleneck resource and the processes the load came from.
String causeText(Json i) {
  final cause = i['cause'] as String?;
  if (cause != 'normal') return causes[cause] ?? cause ?? '-';
  final ev = asMap(i['evidence']);
  final at = asMap(ev['attribution']);
  final consumers = asList(at['consumers']);
  if (consumers.isNotEmpty) {
    return '${resources[at['resource']] ?? 'Load'}: ${consumers.map((c) => consumerLabel(asMap(c))).join(', ')}';
  }
  final top = asMap(ev['top_process']);
  return top['name'] != null ? 'Busiest process: ${top['name']}' : causes['normal']!;
}

String pct(dynamic v) => v is num ? '${v.round()}%' : '-';
String pct01(dynamic v) => v is num ? '${(v * 100).round()}%' : '-';

String rate(dynamic bps) {
  if (bps is! num) return '-';
  return bps >= 1048576 ? '${(bps / 1048576).toStringAsFixed(1)} MB/s' : '${(bps / 1024).round()} KB/s';
}

String capitalise(String s) => s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
String _two(int n) => n.toString().padLeft(2, '0');

DateTime _local(num ts) => DateTime.fromMillisecondsSinceEpoch((ts * 1000).round()).toLocal();

String clock(dynamic ts) {
  if (ts is! num) return '-';
  final d = _local(ts);
  return '${_two(d.hour)}:${_two(d.minute)}:${_two(d.second)}';
}

String when(dynamic ts) {
  if (ts is! num) return '-';
  final d = _local(ts);
  return '${d.day} ${_months[d.month - 1]} ${d.year}, ${_two(d.hour)}:${_two(d.minute)}';
}

String ago(dynamic ts) {
  if (ts is! num) return 'never';
  final s = DateTime.now().millisecondsSinceEpoch / 1000 - ts;
  if (s < 60) return '${s.clamp(0, 59).round()} s ago';
  if (s < 3600) return '${(s / 60).round()} min ago';
  if (s < 86400) return '${(s / 3600).round()} h ago';
  return when(ts);
}
