// ============================================================================
// Antigravity Computer-Use — Picture-in-Picture (PiP) RDP Child Session Host
// Pure C# 5 / .NET Framework 4.0 x64 (csc.exe, zero external dependencies)
// Modes:
//   --probe
//   --enable-child-sessions [--elevated]
//   --pipe <pipeName> --worker <workerExePath> [--width 1280] [--height 800]
// ============================================================================
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
using Microsoft.Win32;

namespace Antigravity.ComputerUse.PiP
{
    [ComImport]
    [Guid("302D8188-0052-4807-806A-362B628F9AC5")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IMsRdpExtendedSettings
    {
        void set_Property([In, MarshalAs(UnmanagedType.BStr)] string bstrPropertyName, [In] ref object pValue);
        [return: MarshalAs(UnmanagedType.Struct)]
        object get_Property([In, MarshalAs(UnmanagedType.BStr)] string bstrPropertyName);
    }

    internal sealed class ProbeInfo
    {
        public string EditionId;
        public bool EditionSupported;
        public bool ChildSessionsEnabled;
        public uint ChildSessionId;
        public bool PipSupported;
        public bool NeedsAdminEnable;
    }

    internal static class Program
    {
        internal const string RUN_KEY_PATH = @"Software\Microsoft\Windows\CurrentVersion\Run";
        internal const string RUN_VALUE_NAME = "AntigravityCuPipBootstrap";
        private const int ATTACH_PARENT_PROCESS = -1;

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSIsChildSessionsEnabled([MarshalAs(UnmanagedType.Bool)] out bool pbEnabled);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSGetChildSessionId(out uint pSessionId);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSEnableChildSessions([MarshalAs(UnmanagedType.Bool)] bool bEnable);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool AttachConsole(int dwProcessId);

        private static void EnsureConsoleAttachedForCli()
        {
            try
            {
                if (!Console.IsOutputRedirected)
                {
                    if (AttachConsole(ATTACH_PARENT_PROCESS))
                    {
                        Stream stdout = Console.OpenStandardOutput();
                        if (stdout != null && stdout != Stream.Null)
                        {
                            StreamWriter writer = new StreamWriter(stdout, new UTF8Encoding(false));
                            writer.AutoFlush = true;
                            Console.SetOut(writer);
                        }
                    }
                }
                else
                {
                    Console.OutputEncoding = new UTF8Encoding(false);
                }
            }
            catch
            {
            }
        }

        private static string EscapeJson(string s)
        {
            if (string.IsNullOrEmpty(s))
            {
                return "";
            }
            StringBuilder sb = new StringBuilder(s.Length + 8);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '\\': sb.Append("\\\\"); break;
                    case '"': sb.Append("\\\""); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20)
                        {
                            sb.Append("\\u");
                            sb.Append(((int)c).ToString("x4"));
                        }
                        else
                        {
                            sb.Append(c);
                        }
                        break;
                }
            }
            return sb.ToString();
        }

        private static string ReadWindowsEditionId()
        {
            try
            {
                using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                {
                    using (RegistryKey key = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion", false))
                    {
                        if (key != null)
                        {
                            object val = key.GetValue("EditionID");
                            if (val != null)
                            {
                                return val.ToString().Trim();
                            }
                        }
                    }
                }
            }
            catch
            {
            }

            try
            {
                using (RegistryKey key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion", false))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("EditionID");
                        if (val != null)
                        {
                            return val.ToString().Trim();
                        }
                    }
                }
            }
            catch
            {
            }

            return "";
        }

        internal static ProbeInfo ProbeEnvironment()
        {
            ProbeInfo info = new ProbeInfo();
            info.EditionId = ReadWindowsEditionId();
            info.EditionSupported = !info.EditionId.StartsWith("Core", StringComparison.OrdinalIgnoreCase);

            bool childEnabled = false;
            try
            {
                bool enabledVal;
                if (WTSIsChildSessionsEnabled(out enabledVal))
                {
                    childEnabled = enabledVal;
                }
            }
            catch
            {
                childEnabled = false;
            }
            info.ChildSessionsEnabled = childEnabled;

            uint childSessionId = 0;
            try
            {
                uint sid;
                if (WTSGetChildSessionId(out sid) && sid != uint.MaxValue)
                {
                    childSessionId = sid;
                }
            }
            catch
            {
                childSessionId = 0;
            }
            info.ChildSessionId = childSessionId;

            info.PipSupported = info.EditionSupported && info.ChildSessionsEnabled;
            info.NeedsAdminEnable = info.EditionSupported && !info.ChildSessionsEnabled;
            return info;
        }

        internal static void CleanupBootstrapRegistryKey()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RUN_KEY_PATH, true))
                {
                    if (key != null && key.GetValue(RUN_VALUE_NAME) != null)
                    {
                        key.DeleteValue(RUN_VALUE_NAME, false);
                    }
                }
            }
            catch
            {
            }
        }

        internal static void WriteBootstrapRegistryKey(string workerExePath, string pipeName, string pauseFlagPath)
        {
            if (string.IsNullOrEmpty(workerExePath))
            {
                return;
            }
            string cmdLine = "\"" + workerExePath + "\" --pipe " + pipeName + " --only-child-session --pause-flag \"" + pauseFlagPath + "\"";
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RUN_KEY_PATH))
            {
                if (key != null)
                {
                    key.SetValue(RUN_VALUE_NAME, cmdLine, RegistryValueKind.String);
                }
            }
        }

        private static int RunProbe()
        {
            EnsureConsoleAttachedForCli();
            ProbeInfo info = ProbeEnvironment();
            string json =
                "{\"ok\":true" +
                ",\"edition_id\":\"" + EscapeJson(info.EditionId) + "\"" +
                ",\"edition_supported\":" + (info.EditionSupported ? "true" : "false") +
                ",\"child_sessions_enabled\":" + (info.ChildSessionsEnabled ? "true" : "false") +
                ",\"child_session_id\":" + info.ChildSessionId.ToString() +
                ",\"pip_supported\":" + (info.PipSupported ? "true" : "false") +
                ",\"needs_admin_enable\":" + (info.NeedsAdminEnable ? "true" : "false") +
                "}";
            Console.WriteLine(json);
            return 0;
        }

        private static int RunEnableChildSessions(bool isElevated)
        {
            EnsureConsoleAttachedForCli();

            ProbeInfo info = ProbeEnvironment();
            if (!info.EditionSupported)
            {
                Console.WriteLine("{\"ok\":false,\"error\":\"Windows Home non supporta Child Sessions.\"}");
                return 21;
            }

            if (info.ChildSessionsEnabled)
            {
                Console.WriteLine("{\"ok\":true,\"child_sessions_enabled\":true,\"signout_required\":true,\"message\":\"Child Sessions abilitate. Se e la prima volta su questo PC, esegui una volta Disconnetti/Riconnetti Windows prima di avviare PiP.\"}");
                return 0;
            }

            bool enabledOk = false;
            int lastErr = 0;
            try
            {
                enabledOk = WTSEnableChildSessions(true);
                if (!enabledOk)
                {
                    lastErr = Marshal.GetLastWin32Error();
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("{\"ok\":false,\"error\":\"" + EscapeJson("WTSEnableChildSessions exception: " + ex.Message) + "\"}");
                return 1;
            }

            if (enabledOk)
            {
                Console.WriteLine("{\"ok\":true,\"child_sessions_enabled\":true,\"signout_required\":true,\"message\":\"Child Sessions abilitate. Se e la prima volta su questo PC, esegui una volta Disconnetti/Riconnetti Windows prima di avviare PiP.\"}");
                return 0;
            }

            if (!isElevated)
            {
                try
                {
                    string exePath = Process.GetCurrentProcess().MainModule.FileName;
                    ProcessStartInfo psi = new ProcessStartInfo();
                    psi.FileName = exePath;
                    psi.Arguments = "--enable-child-sessions --elevated";
                    psi.Verb = "runas";
                    psi.UseShellExecute = true;

                    using (Process elevatedProc = Process.Start(psi))
                    {
                        if (elevatedProc == null)
                        {
                            Console.WriteLine("{\"ok\":false,\"error\":\"Impossibile avviare il processo elevato per abilitare Child Sessions.\"}");
                            return 1;
                        }
                        elevatedProc.WaitForExit();
                        if (elevatedProc.ExitCode == 0)
                        {
                            Console.WriteLine("{\"ok\":true,\"child_sessions_enabled\":true,\"signout_required\":true,\"message\":\"Child Sessions abilitate. Se e la prima volta su questo PC, esegui una volta Disconnetti/Riconnetti Windows prima di avviare PiP.\"}");
                            return 0;
                        }
                        Console.WriteLine("{\"ok\":false,\"error\":\"Abilitazione Child Sessions elevata fallita (exit code " + elevatedProc.ExitCode.ToString() + ").\"}");
                        return elevatedProc.ExitCode != 0 ? elevatedProc.ExitCode : 1;
                    }
                }
                catch (Win32Exception wex)
                {
                    Console.WriteLine("{\"ok\":false,\"error\":\"" + EscapeJson("Elevazione UAC non completata: " + wex.Message) + "\"}");
                    return 5;
                }
                catch (Exception ex)
                {
                    Console.WriteLine("{\"ok\":false,\"error\":\"" + EscapeJson("Errore durante elevazione UAC: " + ex.Message) + "\"}");
                    return 1;
                }
            }

            Console.WriteLine("{\"ok\":false,\"error\":\"WTSEnableChildSessions fallito (Win32 error " + lastErr.ToString() + ").\"}");
            return 1;
        }

        [STAThread]
        private static int Main(string[] args)
        {
            bool modeProbe = false;
            bool modeEnable = false;
            bool isElevated = false;
            string pipeName = "Antigravity_CuPip_Worker";
            string workerExePath = "";
            int desktopWidth = 1280;
            int desktopHeight = 800;

            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string arg = args[i];
                    if (string.Equals(arg, "--probe", StringComparison.OrdinalIgnoreCase))
                    {
                        modeProbe = true;
                    }
                    else if (string.Equals(arg, "--enable-child-sessions", StringComparison.OrdinalIgnoreCase))
                    {
                        modeEnable = true;
                    }
                    else if (string.Equals(arg, "--elevated", StringComparison.OrdinalIgnoreCase))
                    {
                        isElevated = true;
                    }
                    else if (string.Equals(arg, "--pipe", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        pipeName = args[++i];
                    }
                    else if (string.Equals(arg, "--worker", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        workerExePath = args[++i];
                    }
                    else if (string.Equals(arg, "--width", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        int parsedW;
                        if (int.TryParse(args[++i], out parsedW) && parsedW >= 640 && parsedW <= 3840)
                        {
                            desktopWidth = parsedW;
                        }
                    }
                    else if (string.Equals(arg, "--height", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        int parsedH;
                        if (int.TryParse(args[++i], out parsedH) && parsedH >= 480 && parsedH <= 2160)
                        {
                            desktopHeight = parsedH;
                        }
                    }
                }
            }

            if (modeProbe)
            {
                return RunProbe();
            }

            if (modeEnable)
            {
                return RunEnableChildSessions(isElevated);
            }

            ProbeInfo info = ProbeEnvironment();
            if (!info.EditionSupported)
            {
                return 21;
            }
            if (!info.ChildSessionsEnabled)
            {
                return 20;
            }

            if (string.IsNullOrEmpty(workerExePath))
            {
                try
                {
                    string selfDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
                    if (!string.IsNullOrEmpty(selfDir))
                    {
                        string siblingWorker = Path.Combine(selfDir, "ComputerUseWorker.exe");
                        if (File.Exists(siblingWorker))
                        {
                            workerExePath = siblingWorker;
                        }
                    }
                }
                catch
                {
                }
            }

            string pauseDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Antigravity",
                "ComputerUse"
            );
            string pauseFlagPath = Path.Combine(pauseDir, "pip-paused.flag");
            try
            {
                Directory.CreateDirectory(pauseDir);
                if (File.Exists(pauseFlagPath))
                {
                    File.Delete(pauseFlagPath);
                }
            }
            catch
            {
            }

            Application.ApplicationExit += delegate(object sender, EventArgs e)
            {
                CleanupBootstrapRegistryKey();
            };
            AppDomain.CurrentDomain.ProcessExit += delegate(object sender, EventArgs e)
            {
                CleanupBootstrapRegistryKey();
            };

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            try
            {
                using (PiPForm form = new PiPForm(pipeName, workerExePath, pauseFlagPath, desktopWidth, desktopHeight))
                {
                    Application.Run(form);
                }
                return 0;
            }
            finally
            {
                CleanupBootstrapRegistryKey();
            }
        }
    }

    internal sealed class PiPForm : Form
    {
        private sealed class RdpAxHost : AxHost
        {
            public RdpAxHost(string clsid) : base(clsid)
            {
            }
        }

        private static readonly string[] RdpClsids = new string[]
        {
            "A0C63C30-F08D-4AB4-907C-34905D770C7D", // MsRdpClient10NotSafeForScripting
            "8B918B82-7985-4C24-89DF-C33AD2BBFBCD", // MsRdpClient9NotSafeForScripting
            "A3BC03A0-041D-42E3-AD22-882B7865C9C5", // MsRdpClient8NotSafeForScripting
            "54D38BF7-B1EF-4479-9674-1BD6EA465258"  // MsRdpClient7NotSafeForScripting
        };

        private readonly string _pipeName;
        private readonly string _workerExePath;
        private readonly string _pauseFlagPath;
        private readonly int _desktopWidth;
        private readonly int _desktopHeight;

        private Panel _toolbar;
        private Label _lblStatus;
        private Button _btnTogglePause;
        private CheckBox _chkTopMost;
        private Button _btnClose;
        private Panel _rdpContainer;

        private RdpAxHost _rdpHost;
        private object _rdpOcx;
        private System.Windows.Forms.Timer _bootstrapCleanupTimer;
        private bool _isPaused;

        public PiPForm(string pipeName, string workerExePath, string pauseFlagPath, int desktopWidth, int desktopHeight)
        {
            _pipeName = pipeName;
            _workerExePath = workerExePath;
            _pauseFlagPath = pauseFlagPath;
            _desktopWidth = desktopWidth;
            _desktopHeight = desktopHeight;
            _isPaused = false;

            InitializeUi();
        }

        private void InitializeUi()
        {
            this.Text = "Antigravity AI — Desktop Parallelo (PiP)";
            this.Size = new Size(980, 640);
            this.MinimumSize = new Size(640, 420);
            this.FormBorderStyle = FormBorderStyle.Sizable;
            this.StartPosition = FormStartPosition.CenterScreen;
            this.BackColor = Color.FromArgb(15, 23, 42);

            _toolbar = new Panel();
            _toolbar.Dock = DockStyle.Top;
            _toolbar.Height = 36;
            _toolbar.BackColor = Color.FromArgb(30, 41, 59);
            _toolbar.Padding = new Padding(8, 4, 8, 4);

            FlowLayoutPanel leftFlow = new FlowLayoutPanel();
            leftFlow.Dock = DockStyle.Left;
            leftFlow.AutoSize = true;
            leftFlow.WrapContents = false;
            leftFlow.FlowDirection = FlowDirection.LeftToRight;
            leftFlow.BackColor = Color.Transparent;

            _lblStatus = new Label();
            _lblStatus.AutoSize = true;
            _lblStatus.Font = new Font("Segoe UI", 9.0F, FontStyle.Bold);
            _lblStatus.Padding = new Padding(8, 4, 8, 4);
            _lblStatus.Margin = new Padding(0, 2, 10, 0);

            _btnTogglePause = new Button();
            _btnTogglePause.AutoSize = true;
            _btnTogglePause.FlatStyle = FlatStyle.Flat;
            _btnTogglePause.FlatAppearance.BorderColor = Color.FromArgb(100, 116, 139);
            _btnTogglePause.BackColor = Color.FromArgb(51, 65, 85);
            _btnTogglePause.ForeColor = Color.White;
            _btnTogglePause.Font = new Font("Segoe UI", 8.5F, FontStyle.Regular);
            _btnTogglePause.Height = 26;
            _btnTogglePause.Margin = new Padding(0, 1, 10, 0);
            _btnTogglePause.Click += OnTogglePauseClick;

            _chkTopMost = new CheckBox();
            _chkTopMost.Text = "Sempre in primo piano";
            _chkTopMost.AutoSize = true;
            _chkTopMost.ForeColor = Color.FromArgb(226, 232, 240);
            _chkTopMost.Font = new Font("Segoe UI", 8.5F, FontStyle.Regular);
            _chkTopMost.Margin = new Padding(0, 5, 10, 0);
            _chkTopMost.CheckedChanged += delegate(object sender, EventArgs e)
            {
                this.TopMost = _chkTopMost.Checked;
            };

            leftFlow.Controls.Add(_lblStatus);
            leftFlow.Controls.Add(_btnTogglePause);
            leftFlow.Controls.Add(_chkTopMost);

            _btnClose = new Button();
            _btnClose.Text = "Chiudi PiP";
            _btnClose.Dock = DockStyle.Right;
            _btnClose.Width = 96;
            _btnClose.FlatStyle = FlatStyle.Flat;
            _btnClose.FlatAppearance.BorderColor = Color.FromArgb(185, 28, 28);
            _btnClose.BackColor = Color.FromArgb(153, 27, 27);
            _btnClose.ForeColor = Color.White;
            _btnClose.Font = new Font("Segoe UI", 8.5F, FontStyle.Bold);
            _btnClose.Click += delegate(object sender, EventArgs e)
            {
                DisconnectRdpSafe();
                this.Close();
            };

            _toolbar.Controls.Add(leftFlow);
            _toolbar.Controls.Add(_btnClose);

            _rdpContainer = new Panel();
            _rdpContainer.Dock = DockStyle.Fill;
            _rdpContainer.BackColor = Color.Black;

            this.Controls.Add(_rdpContainer);
            this.Controls.Add(_toolbar);

            UpdatePauseUi();

            this.Shown += OnFormShown;
            this.FormClosing += OnPiPFormClosing;
        }

        private void UpdatePauseUi()
        {
            if (_isPaused)
            {
                _lblStatus.Text = "CONTROLLO UTENTE (AI IN PAUSA)";
                _lblStatus.BackColor = Color.FromArgb(234, 88, 12);
                _lblStatus.ForeColor = Color.White;
                _btnTogglePause.Text = "Riprendi AI";
            }
            else
            {
                _lblStatus.Text = "AI ATTIVO";
                _lblStatus.BackColor = Color.FromArgb(22, 163, 74);
                _lblStatus.ForeColor = Color.White;
                _btnTogglePause.Text = "Pausa AI / Prendi Controllo";
            }
        }

        private void OnTogglePauseClick(object sender, EventArgs e)
        {
            try
            {
                if (_isPaused)
                {
                    if (File.Exists(_pauseFlagPath))
                    {
                        File.Delete(_pauseFlagPath);
                    }
                    _isPaused = false;
                }
                else
                {
                    string dir = Path.GetDirectoryName(_pauseFlagPath);
                    if (!string.IsNullOrEmpty(dir))
                    {
                        Directory.CreateDirectory(dir);
                    }
                    string tmpPath = _pauseFlagPath + ".tmp";
                    File.WriteAllText(tmpPath, DateTime.UtcNow.ToString("o"), new UTF8Encoding(false));
                    if (File.Exists(_pauseFlagPath))
                    {
                        File.Delete(_pauseFlagPath);
                    }
                    File.Move(tmpPath, _pauseFlagPath);
                    _isPaused = true;
                }
            }
            catch
            {
                _isPaused = File.Exists(_pauseFlagPath);
            }
            UpdatePauseUi();
        }

        private void OnFormShown(object sender, EventArgs e)
        {
            InitializeAndConnectRdp();
        }

        private void ShowRdpError(string message)
        {
            _rdpContainer.Controls.Clear();
            Label errLabel = new Label();
            errLabel.Dock = DockStyle.Fill;
            errLabel.TextAlign = ContentAlignment.MiddleCenter;
            errLabel.ForeColor = Color.FromArgb(248, 113, 113);
            errLabel.BackColor = Color.FromArgb(15, 23, 42);
            errLabel.Font = new Font("Segoe UI", 10.0F, FontStyle.Regular);
            errLabel.Padding = new Padding(24);
            errLabel.Text = message;
            _rdpContainer.Controls.Add(errLabel);
        }

        private static void SetComProperty(object target, string propertyName, object value)
        {
            target.GetType().InvokeMember(
                propertyName,
                BindingFlags.SetProperty | BindingFlags.Public | BindingFlags.Instance,
                null,
                target,
                new object[] { value }
            );
        }

        private static object GetComProperty(object target, string propertyName)
        {
            return target.GetType().InvokeMember(
                propertyName,
                BindingFlags.GetProperty | BindingFlags.Public | BindingFlags.Instance,
                null,
                target,
                null
            );
        }

        private static object InvokeComMethod(object target, string methodName, object[] args)
        {
            return target.GetType().InvokeMember(
                methodName,
                BindingFlags.InvokeMethod | BindingFlags.Public | BindingFlags.Instance,
                null,
                target,
                args
            );
        }

        private void InitializeAndConnectRdp()
        {
            Exception lastHostError = null;
            RdpAxHost createdHost = null;
            object createdOcx = null;

            for (int i = 0; i < RdpClsids.Length; i++)
            {
                RdpAxHost candidate = null;
                try
                {
                    candidate = new RdpAxHost(RdpClsids[i]);
                    candidate.Dock = DockStyle.Fill;
                    ISupportInitialize init = (ISupportInitialize)candidate;
                    init.BeginInit();
                    _rdpContainer.Controls.Add(candidate);
                    init.EndInit();
                    candidate.CreateControl();

                    object ocx = candidate.GetOcx();
                    if (ocx != null)
                    {
                        createdHost = candidate;
                        createdOcx = ocx;
                        break;
                    }

                    _rdpContainer.Controls.Remove(candidate);
                    candidate.Dispose();
                }
                catch (Exception ex)
                {
                    lastHostError = ex;
                    if (candidate != null)
                    {
                        try { _rdpContainer.Controls.Remove(candidate); } catch { }
                        try { candidate.Dispose(); } catch { }
                    }
                }
            }

            if (createdHost == null || createdOcx == null)
            {
                string errDetail = lastHostError != null ? lastHostError.Message : "ActiveX mstscax.dll non disponibile.";
                ShowRdpError("Impossibile inizializzare il controllo RDP (mstscax.dll):\r\n" + errDetail);
                return;
            }

            _rdpHost = createdHost;
            _rdpOcx = createdOcx;

            try
            {
                SetComProperty(_rdpOcx, "Server", "localhost");
                SetComProperty(_rdpOcx, "DesktopWidth", _desktopWidth);
                SetComProperty(_rdpOcx, "DesktopHeight", _desktopHeight);
                SetComProperty(_rdpOcx, "ColorDepth", 32);

                object adv2 = GetComProperty(_rdpOcx, "AdvancedSettings2");
                if (adv2 != null)
                {
                    SetComProperty(adv2, "SmartSizing", true);
                }

                object adv7 = GetComProperty(_rdpOcx, "AdvancedSettings7");
                if (adv7 != null)
                {
                    SetComProperty(adv7, "EnableCredSspSupport", true);
                }

                IMsRdpExtendedSettings ext = (IMsRdpExtendedSettings)_rdpOcx;
                object vTrue = true;
                ext.set_Property("ConnectToChildSession", ref vTrue);

                // Write temporary zero-admin bootstrap entry in HKCU\...\Run right before Connect()
                Program.WriteBootstrapRegistryKey(_workerExePath, _pipeName, _pauseFlagPath);

                _bootstrapCleanupTimer = new System.Windows.Forms.Timer();
                _bootstrapCleanupTimer.Interval = 25000;
                _bootstrapCleanupTimer.Tick += delegate(object sender, EventArgs e)
                {
                    _bootstrapCleanupTimer.Stop();
                    Program.CleanupBootstrapRegistryKey();
                };
                _bootstrapCleanupTimer.Start();

                InvokeComMethod(_rdpOcx, "Connect", null);
            }
            catch (Exception ex)
            {
                Program.CleanupBootstrapRegistryKey();
                ShowRdpError(
                    "Errore di connessione alla Child Session PiP:\r\n" + ex.Message +
                    "\r\n\r\nSuggerimento: se Child Sessions e stata appena abilitata su questo PC, esegui una volta Disconnetti/Riconnetti Windows."
                );
            }
        }

        private void DisconnectRdpSafe()
        {
            if (_rdpOcx == null)
            {
                return;
            }
            try
            {
                InvokeComMethod(_rdpOcx, "Disconnect", null);
            }
            catch
            {
            }
        }

        private void OnPiPFormClosing(object sender, FormClosingEventArgs e)
        {
            Program.CleanupBootstrapRegistryKey();

            if (_bootstrapCleanupTimer != null)
            {
                try
                {
                    _bootstrapCleanupTimer.Stop();
                    _bootstrapCleanupTimer.Dispose();
                }
                catch
                {
                }
                _bootstrapCleanupTimer = null;
            }

            DisconnectRdpSafe();

            if (_rdpHost != null)
            {
                try
                {
                    _rdpHost.Dispose();
                }
                catch
                {
                }
                _rdpHost = null;
                _rdpOcx = null;
            }
        }
    }
}
