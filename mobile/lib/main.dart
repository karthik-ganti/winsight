// WinSight for Android: the phone companion of the WinSight dashboard.
import 'package:flutter/material.dart';

import 'api.dart';
import 'google.dart';
import 'push.dart';
import 'screens/devices.dart';
import 'screens/incident.dart';
import 'screens/incidents.dart';
import 'screens/login.dart';
import 'screens/settings.dart';
import 'widgets.dart';

final navigatorKey = GlobalKey<NavigatorState>();
final messengerKey = GlobalKey<ScaffoldMessengerState>();

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await Api.instance.load();
  runApp(const WinSightApp());
  await Push.init(
    open: (id) => navigatorKey.currentState?.push(MaterialPageRoute(builder: (_) => IncidentScreen(id))),
    foreground: (title, body, id) => messengerKey.currentState?.showSnackBar(
      SnackBar(
        content: Text('$title\n$body'),
        duration: const Duration(seconds: 8),
        action: id == null
            ? null
            : SnackBarAction(
                label: 'View',
                onPressed: () => navigatorKey.currentState?.push(MaterialPageRoute(builder: (_) => IncidentScreen(id))),
              ),
      ),
    ),
  );
  if (Api.instance.signedIn) await Push.register();
}

ThemeData _theme(Brightness b) => ThemeData(
  colorScheme: ColorScheme.fromSeed(seedColor: brand, brightness: b),
  useMaterial3: true,
  cardTheme: const CardThemeData(elevation: 0.5),
  inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
);

class WinSightApp extends StatefulWidget {
  const WinSightApp({super.key});
  @override
  State<WinSightApp> createState() => _WinSightAppState();
}

class _WinSightAppState extends State<WinSightApp> {
  @override
  void initState() {
    super.initState();
    Api.instance.onLoggedOut = () {
      if (mounted) setState(() {});
      navigatorKey.currentState?.popUntil((r) => r.isFirst);
    };
  }

  Future<void> _signOut() async {
    await Push.unregister();
    await Api.instance.logout();
    await GoogleAuth.instance.signOut(); // the next Google sign-in shows the account picker again
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'WinSight',
      navigatorKey: navigatorKey,
      scaffoldMessengerKey: messengerKey,
      debugShowCheckedModeBanner: false,
      theme: _theme(Brightness.light),
      darkTheme: _theme(Brightness.dark),
      home: Api.instance.signedIn
          ? HomeScreen(onSignOut: _signOut)
          : LoginScreen(
              onSignedIn: () {
                setState(() {});
                Push.register();
              },
            ),
    );
  }
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.onSignOut});
  final VoidCallback onSignOut;
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;
  static const _titles = ['Devices', 'Incidents', 'Settings'];

  @override
  Widget build(BuildContext context) {
    final tabs = [
      DevicesTab(onAddDevice: () => setState(() => _tab = 2)),
      const IncidentsTab(),
      SettingsTab(onSignOut: widget.onSignOut),
    ];
    return Scaffold(
      appBar: AppBar(
        title: Row(
          children: [Image.asset('assets/icon.png', height: 26), const SizedBox(width: 10), Text(_titles[_tab])],
        ),
      ),
      body: tabs[_tab],
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.computer_outlined),
            selectedIcon: Icon(Icons.computer),
            label: 'Devices',
          ),
          NavigationDestination(
            icon: Icon(Icons.notifications_outlined),
            selectedIcon: Icon(Icons.notifications),
            label: 'Incidents',
          ),
          NavigationDestination(
            icon: Icon(Icons.settings_outlined),
            selectedIcon: Icon(Icons.settings),
            label: 'Settings',
          ),
        ],
      ),
    );
  }
}
