// Renders every screen with demo data from a fake server: catches crashes, layout overflow
// and wrong API wiring without a phone or emulator.
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:winsight/api.dart';
import 'package:winsight/google.dart';
import 'package:winsight/labels.dart';
import 'package:winsight/screens/device.dart';
import 'package:winsight/screens/devices.dart';
import 'package:winsight/screens/incident.dart';
import 'package:winsight/screens/incidents.dart';
import 'package:winsight/screens/login.dart';
import 'package:winsight/screens/settings.dart';
import 'package:winsight/theme.dart';
import 'package:winsight/widgets.dart' show LineChart;

final now = DateTime.now().millisecondsSinceEpoch / 1000;

final device = {
  'id': 'd1',
  'name': 'Laptop',
  'hostname': 'demo-pc',
  'os': 'Windows 11 Home',
  'agent_version': '0.8.0',
  'last_seen': now - 5,
  'online': true,
  'state': 'incident',
  'risk': 0.91,
  'status': {
    'cpu_pct': 97.0,
    'mem_pct': 66.0,
    'commit_pct': 62.0,
    'disk_busy_pct': 4.0,
    'net_sent_bps': 3.1e6,
    'net_recv_bps': 2.4e5,
    'top_processes': [
      {'pid': 8124, 'name': 'stress_cpu.exe', 'cpu_pct': 96.0, 'private_mb': 42, 'create_time': now - 600},
      {
        'pid': 4410,
        'name': 'chrome.exe',
        'cpu_pct': 11.0,
        'private_mb': 820,
        'role': 'tab',
        'role_label': 'Chrome tab',
        'tab_label': 'www.youtube.com (hidden tab)',
        'tabs': [
          {'site': 'www.youtube.com', 'tab_id': 31, 'title': 'Lo-fi beats', 'audible': true, 'frame': 'main'},
        ],
      },
    ],
    'suspended': [
      {'pid': 999, 'name': 'paused_app.exe'},
    ],
    'top_network': [
      {'pid': 7720, 'name': 'svc_update.pyw', 'net_bps': 3.0e6, 'remote_ips_60s': 1, 'half_open': 0},
    ],
  },
};

final cpuIncident = {
  'id': 'i1',
  'device_id': 'd1',
  'kind': 'slowdown',
  'status': 'open',
  'started_at': now - 240,
  'risk': 0.91,
  'cause': 'cpu_runaway',
  'confidence': 0.94,
  'uncertain': false,
  'summary': 'stress_cpu.exe is using 96% CPU; the PC is slowing down.',
  'explanation': [
    {'feature': 'cpu', 'label': 'CPU use (1 min)', 'value': 97.2, 'shap': 2.1},
    {'feature': 'mem', 'label': 'Memory growth (MB/min)', 'value': 2, 'shap': -0.6},
  ],
  'evidence': {
    'top_process': {'pid': 8124, 'name': 'stress_cpu.exe', 'cpu_pct': 96.0, 'create_time': now - 600},
    'warning_reasons': ['CPU use has been above 95% for 2 minutes'],
    'time_to_impact_s': 40,
    'timeline': [
      for (var i = 0; i < 15; i++) {'ts': now - 240 + 5 * i, 'state': 'incident', 'risk': 0.8, 'cause': 'cpu_runaway'},
    ],
  },
  'recommendations': ['Suspend or end stress_cpu.exe if you do not need it'],
  'commands': [
    {
      'id': 'c1',
      'action': 'suspend',
      'target': {'pid': 8124, 'name': 'stress_cpu.exe'},
      'status': 'succeeded',
      'created_at': now - 60,
      'result': {'detail': 'suspended', 'recovered': true},
    },
  ],
};

final netIncident = {
  'id': 'i2',
  'device_id': 'd1',
  'kind': 'network',
  'status': 'open',
  'started_at': now - 900,
  'cause': 'suspicious_upload',
  'confidence': 0.88,
  'uncertain': false,
  'summary': 'This PC has been uploading about 3 MB/s for 2 minutes in the background.',
  'explanation': [],
  'recommendations': [],
  'commands': [],
  'evidence': {
    'network': {
      'kinds': ['upload'],
      'reasons': ['steady upload of 3.0 MB/s for 115 s'],
      'up_bps': 3.1e6,
      'down_bps': 2.4e5,
      'remote_ips': 1,
      'rx_pps': 210,
      'candidates': ['svc_update.pyw', 'OneDrive.exe'],
    },
  },
};

final normalIncident = {
  'id': 'i3',
  'device_id': 'd1',
  'kind': 'predicted',
  'status': 'resolved',
  'started_at': now - 86400,
  'ended_at': now - 86000,
  'cause': 'normal',
  'confidence': 0.41,
  'uncertain': true,
  'risk': 0.62,
  'summary': 'Memory pressure rose, then recovered.',
  'explanation': [],
  'recommendations': [],
  'commands': [],
  'evidence': {
    'attribution': {
      'resource': 'memory',
      'consumers': [
        {
          'name': 'chrome.exe',
          'count': 14,
          'private_mb': 3120,
          'tab': {'label': 'www.figma.com'},
        },
        {'name': 'MsMpEng.exe', 'private_mb': 410, 'what': 'Microsoft Defender antivirus'},
      ],
    },
  },
};

// Agent 0.8.1: programs grouped, plain names, and programs WinSight may not change.
const wmiNote =
    'Part of Windows. It runs with administrator (SYSTEM) rights, and WinSight runs without administrator '
    'rights, so it cannot pause or end it.';
final device2 = {
  ...device,
  'id': 'd2',
  'agent_version': '0.8.1',
  'status': {
    ...(device['status'] as Map<String, dynamic>),
    'programs': [
      {
        'pid': 7100, 'name': 'python.exe', 'display_name': 'Python', 'about': 'A Python script', 'category': 'app',
        'can_act': true,
        'count': 17, 'total_cpu_pct': 92.0, 'total_private_mb': 640.0, 'create_time': now - 300,
      },
      {
        'pid': 4410, 'name': 'chrome.exe', 'display_name': 'Google Chrome', 'about': 'Web browser',
        'category': 'browser', 'can_act': true,
        'count': 21, 'total_cpu_pct': 5.0, 'total_private_mb': 1736.0, 'publisher': 'Google LLC',
      },
      {
        'pid': 5332, 'name': 'svchost.exe', 'display_name': 'Windows service: Windows Management Instrumentation',
        'category': 'windows', 'can_act': false, 'note': wmiNote, 'count': 1, 'total_cpu_pct': 6.5,
        'total_private_mb': 30.0,
      },
    ],
  },
};
final wmiIncident = {
  ...cpuIncident,
  'id': 'i4',
  'confidence': 0.97,
  'uncertain': true,
  'summary': 'The system is responding slowly. Most likely cause: runaway CPU process (97%), but it could also be '
      'suspicious activity.',
  'commands': [],
  'recommendations': ['Windows service: Windows Management Instrumentation (svchost.exe) is using most of the CPU.', wmiNote],
  'evidence': {
    'candidates': ['cpu_runaway', 'suspicious'],
    'top_process': {
      'pid': 5332, 'name': 'svchost.exe', 'display_name': 'Windows service: Windows Management Instrumentation',
      'category': 'windows', 'can_act': false, 'note': wmiNote, 'cpu_pct': 6.5,
    },
  },
};

// Agent 0.8.4: a worker pool (python.exe that started 42 python.exe workers).
final poolIncident = {
  ...cpuIncident,
  'id': 'i5',
  'commands': [],
  'recommendations': ['Python, with its 42 worker processes, is using most of the CPU.'],
  'evidence': {
    'top_process': {
      'pid': 16800, 'name': 'python.exe', 'display_name': 'Python', 'about': 'A Python script', 'category': 'app',
      'can_act': true, 'tree': true, 'children': 42, 'cpu_pct': 100.0, 'create_time': now - 400,
    },
    'process_group': {'name': 'python', 'count': 43},
  },
};

final posted = <String, Map<String, dynamic>>{};

http.Client fakeServer({int status = 200}) => MockClient((req) async {
  if (status != 200) return http.Response('{"detail": "Invalid or expired token"}', status);
  final p = req.url.path;
  if (req.method == 'POST' || req.method == 'PUT') {
    posted[p] = req.body.isEmpty ? {} : jsonDecode(req.body) as Map<String, dynamic>;
    return http.Response('{"ok": true}', p.endsWith('/commands') ? 201 : 200);
  }
  final Object? body = switch (p) {
    '/api/devices' => [device],
    '/api/devices/d1' => device,
    '/api/devices/d2' => device2,
    '/api/devices/d2/snapshots' || '/api/devices/d2/commands' => [],
    '/api/incidents/i4' => wmiIncident,
    '/api/incidents/i5' => poolIncident,
    '/api/app/latest' => {'version': '9.9.9', 'build': 999, 'url': '/download/app'},
    '/api/devices/d1/snapshots' => [
      for (var k = 0; k < 30; k++) {'ts': now - (29 - k) * 120, 'cpu_pct': 20 + k * 2.5, 'mem_pct': 60, 'risk': k / 30},
    ],
    '/api/devices/d1/commands' => cpuIncident['commands'],
    '/api/incidents' => [cpuIncident, netIncident, normalIncident],
    '/api/incidents/i1' => cpuIncident,
    '/api/incidents/i2' => netIncident,
    '/api/incidents/i3' => normalIncident,
    '/api/me' => {'id': 'u1', 'email': 'demo@example.com', 'name': 'Demo', 'email_alerts': true},
    '/api/config' => {'telegram': false, 'email': false, 'app_push': true, 'app_download': '/download/app'},
    _ => null,
  };
  return body == null ? http.Response('{"detail": "Not found"}', 404) : http.Response(jsonEncode(body), 200);
});

Future<void> show(WidgetTester tester, Widget w, {double width = 1080, Brightness brightness = Brightness.light}) async {
  tester.view.physicalSize = Size(width, 2400);
  tester.view.devicePixelRatio = width >= 1080 ? 3 : 2;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(theme: winsightTheme(brightness), home: Scaffold(body: w)));
  for (var i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

Future<void> scrollTo(WidgetTester tester, Finder f) =>
    tester.scrollUntilVisible(f, 300, scrollable: find.byType(Scrollable).first);

void main() {
  setUp(() {
    posted.clear();
    FlutterSecureStorage.setMockInitialValues({});
    Api.instance.useForTests(fakeServer());
  });

  testWidgets('devices tab lists the PC and its open incidents', (tester) async {
    await show(tester, DevicesTab(onAddDevice: () {}));
    expect(find.text('Needs attention'), findsOneWidget);
    expect(find.text('2 open'), findsOneWidget); // the resolved incident is not listed
    expect(find.text('Runaway CPU process'), findsOneWidget);
    expect(find.textContaining('1 of 1 PC online · 1 needs attention'), findsOneWidget);
    await scrollTo(tester, find.text('Laptop'));
    expect(find.text('Laptop'), findsOneWidget);
    expect(find.text('Slowing down'), findsOneWidget); // the headline of the open incident
    expect(find.text('stress_cpu.exe is using most of the CPU.'), findsOneWidget);
    expect(find.text('97%'), findsOneWidget);
    expect(find.text('Update available'), findsOneWidget); // the server has a newer build
    expect(find.text('WinSight 9.9.9 is available. You have $appVersion.'), findsOneWidget);
    expect(find.text('Download update'), findsOneWidget);
    await tester.pumpWidget(const SizedBox()); // stop the refresh timer
  });

  for (final width in [1080.0, 640.0]) {
    testWidgets('device screen shows metrics, processes, network and paused programs (width $width)', (tester) async {
      await show(tester, const DeviceScreen('d1'), width: width);
      expect(find.text('stress_cpu.exe'), findsOneWidget);
      expect(find.textContaining('www.youtube.com (hidden tab)'), findsOneWidget);
      await scrollTo(tester, find.text('Paused by WinSight'));
      expect(find.text('Resume'), findsOneWidget);
      await scrollTo(tester, find.text('svc_update.pyw'));
      expect(find.text('svc_update.pyw'), findsOneWidget);
      await scrollTo(tester, find.text('Remove this device'));
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('action sheet needs confirmation and sends a tab action with the site', (tester) async {
    await show(tester, const DeviceScreen('d1'));
    await tester.ensureVisible(find.byTooltip('Actions').at(1));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Actions').at(1)); // chrome.exe, which has a tab
    await tester.pumpAndSettle();
    expect(find.text('Close the browser tab'), findsOneWidget);
    final send = find.widgetWithText(FilledButton, 'Send');
    expect(tester.widget<FilledButton>(send).onPressed, isNull); // not confirmed yet
    await tester.tap(find.text('I understand this changes a running program on my PC.'));
    await tester.pump();
    await tester.tap(send);
    await tester.pumpAndSettle();
    final body = posted['/api/devices/d1/commands']!;
    expect(body['action'], 'close_tab');
    expect(body['pid'], 4410);
    expect(body['tab_id'], 31);
    expect(body['site'], 'www.youtube.com');
    expect(body['confirm'], true);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('busiest programs show plain names and lock programs WinSight cannot change', (tester) async {
    await show(tester, const DeviceScreen('d2'), width: 640);
    expect(find.text('Busiest programs'), findsOneWidget);
    expect(find.text('Python'), findsOneWidget);
    expect(find.text('Google Chrome'), findsOneWidget);
    expect(find.text('Windows service: Windows Management Instrumentation'), findsOneWidget);
    expect(find.text('A Python script · python.exe · 17 processes'), findsOneWidget);
    expect(find.text('Web browser · chrome.exe · 21 processes'), findsOneWidget);
    expect(find.text('CPU 92%'), findsOneWidget);
    expect(find.text('Memory 1.7 GB'), findsOneWidget);
    expect(find.text('Windows'), findsOneWidget); // lock badge
    expect(find.byTooltip('Actions'), findsNWidgets(2)); // not on the Windows service
    expect(find.text(adminNote), findsOneWidget);
    await tester.ensureVisible(find.text('Windows'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Windows'));
    await tester.pumpAndSettle();
    expect(find.text('Part of Windows'), findsOneWidget);
    expect(find.text(wmiNote), findsOneWidget);
    await tester.tap(find.text('OK'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byTooltip('Actions').first);
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Actions').first);
    await tester.pumpAndSettle();
    expect(find.text('Action on Python'), findsOneWidget);
    expect(find.textContaining('Busiest of its 17 processes: python.exe, PID 7100'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('an action on a worker pool always covers all its workers', (tester) async {
    await show(tester, const IncidentScreen('i5'), width: 640);
    await scrollTo(tester, find.textContaining('Take action on'));
    await tester.ensureVisible(find.textContaining('Take action on'));
    await tester.pumpAndSettle();
    await tester.tap(find.textContaining('Take action on'));
    await tester.pumpAndSettle();
    expect(find.text('Applies to Python and all 42 of its worker processes, so the whole program stops using the CPU.'),
        findsOneWidget);
    expect(find.textContaining('Also apply'), findsNothing); // nothing to forget to tick
    expect(find.textContaining('the process that started the others'), findsOneWidget);
    await tester.tap(find.text('I understand this changes a running program on my PC.'));
    await tester.pump();
    await tester.tap(find.widgetWithText(FilledButton, 'Send'));
    await tester.pumpAndSettle();
    final body = posted['/api/devices/d1/commands']!;
    expect(body['action'], 'suspend');
    expect(body['pid'], 16800);
    expect(body['tree'], true);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('incident on a Windows program explains why and offers no action', (tester) async {
    await show(tester, const IncidentScreen('i4'), width: 640);
    expect(find.text('Not certain'), findsOneWidget);
    expect(find.textContaining('but the evidence also fits Suspicious activity'), findsOneWidget);
    await scrollTo(tester, find.text('What you can do'));
    expect(find.text('Windows service: Windows Management Instrumentation'), findsOneWidget); // the program involved
    expect(find.text(wmiNote), findsWidgets);
    expect(find.textContaining('Take action on'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('incident screen tells the story: what happened, why, what is involved, what to do', (tester) async {
    await show(tester, const IncidentScreen('i1'));
    expect(find.text('Runaway CPU process'), findsOneWidget);
    expect(find.textContaining('94% confident'), findsOneWidget);
    expect(find.textContaining('Slowdown · Laptop'), findsOneWidget);
    expect(find.text('Open'), findsOneWidget);
    expect(find.text('Not certain'), findsNothing);
    expect(find.text('What happened'), findsOneWidget);
    expect(find.text('Expected impact in about 40 s'), findsOneWidget);
    await scrollTo(tester, find.text('Why WinSight thinks so'));
    expect(find.text('CPU use (1 min)'), findsOneWidget);
    expect(find.text('97.2'), findsOneWidget);
    expect(find.text('Points to this cause'), findsOneWidget);
    await scrollTo(tester, find.text('What is involved'));
    await scrollTo(tester, find.textContaining('Take action on stress_cpu.exe'));
    await scrollTo(tester, find.text('Acknowledge'));
    await tester.tap(find.text('Acknowledge'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(posted.containsKey('/api/incidents/i1/ack'), isTrue);
    expect(find.textContaining('recovered'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('network incident lists candidate programs instead of naming one', (tester) async {
    await show(tester, const IncidentScreen('i2'));
    await scrollTo(tester, find.textContaining('most likely first: svc_update.pyw, OneDrive.exe'));
    expect(find.text('3.0 MB/s'), findsOneWidget);
    expect(find.text('Take action on'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('"no known fault" incident shows where the load came from', (tester) async {
    await show(tester, const IncidentScreen('i3'));
    expect(find.textContaining('High memory use: www.figma.com in chrome.exe'), findsOneWidget);
    await scrollTo(tester, find.text('Where the load came from'));
    expect(find.textContaining('Microsoft Defender antivirus'), findsOneWidget);
    expect(find.text('3.0 GB'), findsOneWidget); // memory of the Chrome processes
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('incidents tab and settings render', (tester) async {
    await show(tester, const IncidentsTab());
    expect(find.textContaining('Unusual network activity'), findsOneWidget);
    expect(find.text('3 incidents · 2 open'), findsOneWidget);
    await tester.tap(find.text('Resolved').first); // the filter, above the list
    await tester.pump();
    expect(find.textContaining('Unusual network activity'), findsNothing);
    expect(find.textContaining('High memory use'), findsOneWidget);
    await tester.tap(find.text('All'));
    await tester.pump();
    await tester.pumpWidget(const SizedBox());
    await show(tester, SettingsTab(onSignOut: () {}));
    expect(find.text('Add a Windows PC'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, 'Office PC');
    await tester.tap(find.text('Get code'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(posted['/api/devices/enroll-code'], {'device_name': 'Office PC'});
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('an expired session sends the user back to sign-in', (tester) async {
    var loggedOut = false;
    Api.instance.useForTests(fakeServer(status: 401));
    Api.instance.onLoggedOut = () => loggedOut = true;
    await show(tester, DevicesTab(onAddDevice: () {}));
    expect(loggedOut, isTrue);
    expect(find.text('Please sign in again'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  }, skip: false);

  group('Sign in with Google', () {
    tearDown(() => GoogleAuth.instance.fake = null);

    // The busy spinner never settles, so step through a few frames instead of pumpAndSettle.
    Future<void> frames(WidgetTester tester) async {
      for (var i = 0; i < 8; i++) {
        await tester.pump(const Duration(milliseconds: 60));
      }
    }

    testWidgets('connects an existing account once, with its password', (tester) async {
      final calls = <Map<String, dynamic>>[];
      Api.instance.useForTests(MockClient((req) async {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        calls.add({'path': req.url.path, ...body});
        if (!body.containsKey('password')) {
          return http.Response(jsonEncode({'detail': {
            'code': 'password_required',
            'email': 'demo@example.com',
            'message': 'Enter the WinSight password of demo@example.com once to connect Google',
          }}), 409);
        }
        return http.Response('{"access_token": "t-google", "token_type": "bearer"}', 200);
      }), token: null);
      GoogleAuth.instance.fake = () async => 'google-id-token';
      var signedIn = false;
      await show(tester, LoginScreen(onSignedIn: () => signedIn = true));
      await tester.tap(find.text('Sign in with Google'));
      await frames(tester);
      expect(find.text('Connect Google to your account'), findsOneWidget);
      expect(find.textContaining('demo@example.com already has a WinSight account'), findsOneWidget);
      await tester.enterText(find.widgetWithText(TextField, 'WinSight password'), 'correct-horse');
      await tester.tap(find.text('Connect'));
      await frames(tester);
      expect(signedIn, isTrue);
      expect(Api.instance.signedIn, isTrue);
      expect(calls.map((c) => c['path']), ['/api/auth/google', '/api/auth/google']);
      expect(calls.first['id_token'], 'google-id-token');
      expect(calls.first.containsKey('password'), isFalse);
      expect(calls.last['password'], 'correct-horse');
      expect(calls.last['remember'], isTrue);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a connected account signs in at once; a closed account picker says nothing', (tester) async {
      var calls = 0;
      Api.instance.useForTests(MockClient((req) async {
        calls++;
        return http.Response('{"access_token": "t", "token_type": "bearer"}', 200);
      }), token: null);
      GoogleAuth.instance.fake = () async => throw GoogleAuthError('Google sign-in was closed', canceled: true);
      var signedIn = false;
      await show(tester, LoginScreen(onSignedIn: () => signedIn = true));
      await tester.tap(find.text('Sign in with Google'));
      await frames(tester);
      expect(calls, 0);
      expect(signedIn, isFalse);
      expect(find.byType(SnackBar), findsNothing);
      GoogleAuth.instance.fake = () async => 'google-id-token';
      await tester.tap(find.text('Sign in with Google'));
      await frames(tester);
      expect(calls, 1);
      expect(signedIn, isTrue);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a server refusal is shown to the user', (tester) async {
      Api.instance.useForTests(MockClient((req) async => http.Response(
        '{"detail": "No WinSight account uses new@example.com, and this server does not accept new accounts"}', 403)),
        token: null);
      GoogleAuth.instance.fake = () async => 'google-id-token';
      var signedIn = false;
      await show(tester, LoginScreen(onSignedIn: () => signedIn = true));
      expect(find.text('Sign up with Google'), findsNothing);
      await tester.tap(find.text('New here? Create an account'));
      await tester.pump();
      await tester.tap(find.text('Sign up with Google'));
      await frames(tester);
      expect(signedIn, isFalse);
      expect(find.textContaining('does not accept new accounts'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('settings say whether Google is connected', (tester) async {
      await show(tester, SettingsTab(onSignOut: () {}));
      await scrollTo(tester, find.textContaining('Sign in with Google: not connected'));
      expect(find.textContaining('Sign in with Google: not connected'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('touching the chart shows the values at that moment', (tester) async {
    await show(tester, const DeviceScreen('d1'));
    final chart = find.byType(LineChart);
    await tester.ensureVisible(chart);
    await tester.pumpAndSettle();
    expect(find.text('Risk'), findsNothing); // only the end label 'Risk ' with its value
    final g = await tester.startGesture(tester.getCenter(chart) - const Offset(40, 0));
    await tester.pump();
    expect(find.text('Risk'), findsOneWidget); // the tooltip
    await g.up();
    await tester.pump();
    expect(find.text('Risk'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  for (final (name, screen) in [
    ('device', const DeviceScreen('d1')),
    ('no known fault', const IncidentScreen('i3')),
    ('network', const IncidentScreen('i2')),
  ]) {
    testWidgets('renders in dark mode without layout errors: $name', (tester) async {
      await show(tester, screen, width: 640, brightness: Brightness.dark);
      final scroll = find.byType(Scrollable).first;
      for (var n = 0; n < 8; n++) {
        await tester.drag(scroll, const Offset(0, -500));
        await tester.pump();
      }
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
    });
  }

  test('labels match the dashboard', () {
    expect(rate(3.1e6), '3.0 MB/s');
    expect(rate(20480), '20 KB/s');
    expect(pct01(0.914), '91%');
    expect(causeText(normalIncident), 'High memory use: www.figma.com in chrome.exe, MsMpEng.exe');
    expect(causeText({'cause': 'normal', 'evidence': {}}), 'No known fault pattern');
    expect(ago(DateTime.now().millisecondsSinceEpoch / 1000 - 30), '30 s ago');
    expect(fmtVal(97.2), '97.2');
    expect(fmtVal(2), '2');
    expect(fmtVal(12345), '12,345');
    expect(dur(0, 40), '40 s');
    expect(health(state: 'ok', online: true, programs: [{'display_name': 'Google Chrome'}]).text,
        'Nothing unusual. Busiest program: Google Chrome.');
    expect(health(online: false, lastSeen: 0).tone, Tone.off);
    expect(incidentLine(cpuIncident), 'stress_cpu.exe is using most of the CPU.');
  });
}
