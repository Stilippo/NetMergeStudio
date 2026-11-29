using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Threading;
using System.Windows.Forms;

namespace NetMergeStudio
{
    static class Program
    {
        private const int Port = 8765;
        private static readonly string BaseUrl = "http://127.0.0.1:" + Port;
        private static Process _backendProc;
        private static NotifyIcon _trayIcon;
        private static Mutex _mutex;

        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool createdNew;
            _mutex = new Mutex(true, "Local\\NetMergeStudio_SingleInstance_8765", out createdNew);
            if (!createdNew)
            {
                // Already running: just re-open the GUI window
                OpenAppWindow(BaseUrl);
                return;
            }

            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string serverScript = Path.Combine(baseDir, "app", "server.py");
            if (!File.Exists(serverScript))
            {
                MessageBox.Show(
                    "File app\\server.py non trovato in:\n" + baseDir,
                    "NetMerge Studio",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            if (!StartBackend(baseDir, serverScript))
            {
                return;
            }

            // Wait up to 12 seconds for local backend HTTP server to become ready
            bool ready = WaitForServer(12000);
            if (!ready)
            {
                MessageBox.Show(
                    "Il server locale di NetMerge Studio non si è avviato in tempo.\nVerifica che Python sia installato correttamente.",
                    "NetMerge Studio",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
            }

            OpenAppWindow(BaseUrl);

            // System tray icon so user can reopen window or cleanly stop engine & exit
            Icon appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            ContextMenuStrip menu = new ContextMenuStrip();
            ToolStripMenuItem openItem = new ToolStripMenuItem("Apri NetMerge Studio");
            openItem.Font = new Font(openItem.Font, FontStyle.Bold);
            openItem.Click += (s, e) => OpenAppWindow(BaseUrl);

            ToolStripMenuItem exitItem = new ToolStripMenuItem("Ferma Aggregazione e Esci");
            exitItem.Click += (s, e) => ShutdownAndExit();

            menu.Items.Add(openItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(exitItem);

            _trayIcon = new NotifyIcon
            {
                Icon = appIcon ?? SystemIcons.Application,
                Text = "NetMerge Studio — Aggregatore di Rete",
                ContextMenuStrip = menu,
                Visible = true
            };
            _trayIcon.DoubleClick += (s, e) => OpenAppWindow(BaseUrl);

            Application.ApplicationExit += (s, e) => CleanupBackend();
            Application.Run();
        }

        private static bool IsUsablePython(string path)
        {
            if (string.IsNullOrWhiteSpace(path) || !File.Exists(path)) return false;
            // Skip Microsoft Store 0-byte WindowsApps stub
            if (path.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0) return false;
            try
            {
                return new FileInfo(path).Length > 1024;
            }
            catch { return false; }
        }

        private static string FindPythonExecutable()
        {
            string[] names = { "pythonw.exe", "python.exe" };
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string name in names)
            {
                foreach (string dir in pathEnv.Split(';'))
                {
                    if (string.IsNullOrWhiteSpace(dir)) continue;
                    try
                    {
                        string full = Path.Combine(dir.Trim(), name);
                        if (IsUsablePython(full)) return full;
                    }
                    catch { }
                }
            }

            // Common install directories fallback (handles Admin PATH differences)
            string[] roots =
            {
                @"C:\Python314", @"C:\Python313", @"C:\Python312", @"C:\Python311",
                Environment.ExpandEnvironmentVariables(@"%LocalAppData%\Programs\Python\Python314"),
                Environment.ExpandEnvironmentVariables(@"%LocalAppData%\Programs\Python\Python313"),
                Environment.ExpandEnvironmentVariables(@"%LocalAppData%\Programs\Python\Python312"),
                Environment.ExpandEnvironmentVariables(@"%ProgramFiles%\Python314"),
                Environment.ExpandEnvironmentVariables(@"%ProgramFiles%\Python313")
            };
            foreach (string root in roots)
            {
                foreach (string name in names)
                {
                    string full = Path.Combine(root, name);
                    if (IsUsablePython(full)) return full;
                }
            }
            return "python.exe";
        }

        private static bool StartBackend(string baseDir, string serverScript)
        {
            try
            {
                string py = FindPythonExecutable();
                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = py,
                    Arguments = string.Format("\"{0}\" --port {1}", serverScript, Port),
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                _backendProc = Process.Start(psi);
                return _backendProc != null;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "Impossibile avviare Python:\n" + ex.Message,
                    "NetMerge Studio",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return false;
            }
        }

        private static bool WaitForServer(int timeoutMs)
        {
            Stopwatch sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                if (_backendProc != null && _backendProc.HasExited)
                {
                    return false;
                }
                try
                {
                    HttpWebRequest req = (HttpWebRequest)WebRequest.Create(BaseUrl + "/api/ping");
                    req.Timeout = 1000;
                    req.Proxy = null;
                    using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                    {
                        if ((int)resp.StatusCode == 200) return true;
                    }
                }
                catch { }
                Thread.Sleep(150);
            }
            return false;
        }

        private static void OpenAppWindow(string url)
        {
            string[] browsers =
            {
                Environment.ExpandEnvironmentVariables(@"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                Environment.ExpandEnvironmentVariables(@"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
                Environment.ExpandEnvironmentVariables(@"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                Environment.ExpandEnvironmentVariables(@"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
                Environment.ExpandEnvironmentVariables(@"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe")
            };

            foreach (string exe in browsers)
            {
                if (!string.IsNullOrEmpty(exe) && File.Exists(exe))
                {
                    try
                    {
                        Process.Start(new ProcessStartInfo
                        {
                            FileName = exe,
                            Arguments = string.Format("--app={0} --window-size=1280,840", url),
                            UseShellExecute = false
                        });
                        return;
                    }
                    catch { }
                }
            }

            try
            {
                Process.Start(new ProcessStartInfo { FileName = url, UseShellExecute = true });
            }
            catch { }
        }

        private static void ShutdownAndExit()
        {
            if (_trayIcon != null)
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
                _trayIcon = null;
            }
            CleanupBackend();
            Application.Exit();
        }

        private static void CleanupBackend()
        {
            // Ask backend to stop net-merge cleanly first
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(BaseUrl + "/api/engine/stop");
                req.Method = "POST";
                req.ContentLength = 2;
                req.ContentType = "application/json";
                req.Timeout = 1500;
                req.Proxy = null;
                using (Stream s = req.GetRequestStream())
                {
                    byte[] body = System.Text.Encoding.UTF8.GetBytes("{}");
                    s.Write(body, 0, body.Length);
                }
                using (req.GetResponse()) { }
            }
            catch { }

            try
            {
                if (_backendProc != null && !_backendProc.HasExited)
                {
                    _backendProc.Kill();
                    _backendProc.WaitForExit(2000);
                }
            }
            catch { }

            try
            {
                if (_mutex != null)
                {
                    _mutex.ReleaseMutex();
                    _mutex.Dispose();
                    _mutex = null;
                }
            }
            catch { }
        }
    }
}
