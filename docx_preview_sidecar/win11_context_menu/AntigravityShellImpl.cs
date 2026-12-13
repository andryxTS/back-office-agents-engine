using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace AntigravityShell
{
    internal static class ContextMenuLogger
    {
        private const long MaxLogBytes = 256 * 1024;
        private const int RetainLinesOnRotate = 200;
        private static readonly object SyncRoot = new object();
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);

        public static string GetAssemblyDirectory()
        {
            try
            {
                string loc = typeof(AntigravityExplorerCommand).Assembly.Location;
                if (!string.IsNullOrEmpty(loc))
                {
                    string dir = Path.GetDirectoryName(loc);
                    if (!string.IsNullOrEmpty(dir))
                    {
                        return dir;
                    }
                }
            }
            catch
            {
                // Fallback below
            }

            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                if (!string.IsNullOrEmpty(baseDir))
                {
                    return baseDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                }
            }
            catch
            {
                // Ignore
            }

            return null;
        }

        private static string ResolveLogPath()
        {
            string dir = GetAssemblyDirectory();
            if (!string.IsNullOrEmpty(dir))
            {
                return Path.Combine(dir, "context_menu.log");
            }
            return Path.Combine(Path.GetTempPath(), "antigravity_context_menu.log");
        }

        public static void Info(string message)
        {
            Write("INFO", message);
        }

        public static void Warn(string message)
        {
            Write("WARN", message);
        }

        public static void Error(string message)
        {
            Write("ERROR", message);
        }

        private static void Write(string level, string message)
        {
            string timestamp = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff");
            int pid = 0;
            try
            {
                pid = Process.GetCurrentProcess().Id;
            }
            catch
            {
                // Ignore
            }

            int tid = Thread.CurrentThread.ManagedThreadId;
            string line = string.Format("[{0}] [{1}] [pid={2} tid={3}] {4}", timestamp, level, pid, tid, message ?? string.Empty);

            lock (SyncRoot)
            {
                string logPath = ResolveLogPath();
                try
                {
                    RotateIfNeeded(logPath);
                    File.AppendAllText(logPath, line + Environment.NewLine, Utf8NoBom);
                }
                catch
                {
                    try
                    {
                        string fallback = Path.Combine(Path.GetTempPath(), "antigravity_context_menu.log");
                        if (!string.Equals(logPath, fallback, StringComparison.OrdinalIgnoreCase))
                        {
                            RotateIfNeeded(fallback);
                            File.AppendAllText(fallback, line + Environment.NewLine, Utf8NoBom);
                        }
                    }
                    catch
                    {
                        // Never block Explorer/COM on logging errors
                    }
                }
            }
        }

        private static void RotateIfNeeded(string logPath)
        {
            FileInfo fi = new FileInfo(logPath);
            if (!fi.Exists || fi.Length <= MaxLogBytes)
            {
                return;
            }

            string[] lines = File.ReadAllLines(logPath, Utf8NoBom);
            if (lines.Length > RetainLinesOnRotate)
            {
                int start = lines.Length - RetainLinesOnRotate;
                string[] tail = new string[RetainLinesOnRotate];
                Array.Copy(lines, start, tail, 0, RetainLinesOnRotate);
                File.WriteAllLines(logPath, tail, Utf8NoBom);
            }
            else
            {
                File.WriteAllText(logPath, string.Empty, Utf8NoBom);
            }
        }
    }
    internal static class Guids
    {
        public static readonly Guid ChatCommandClsid = new Guid("7A9E4B21-6C3D-4F18-9A5E-2B8C1D4E3F01");
        public static readonly Guid PreviewCommandClsid = new Guid("7A9E4B21-6C3D-4F18-9A5E-2B8C1D4E3F02");
        public static readonly Guid CanonicalName = new Guid("8B1F5C32-7D4E-4A29-8B6F-3C9D2E5F4002");
        public static readonly Guid InjectChatCanonicalName = new Guid("8B1F5C32-7D4E-4A29-8B6F-3C9D2E5F4003");
        public static readonly Guid OpenPreviewCanonicalName = new Guid("8B1F5C32-7D4E-4A29-8B6F-3C9D2E5F4004");
    }

    internal static class HResult
    {
        public const int S_OK = 0;
        public const int S_FALSE = 1;
        public const int E_NOTIMPL = unchecked((int)0x80004001);
        public const int E_NOINTERFACE = unchecked((int)0x80004002);
        public const int E_POINTER = unchecked((int)0x80004003);
        public const int E_FAIL = unchecked((int)0x80004005);
        public const int CLASS_E_NOAGGREGATION = unchecked((int)0x80040110);
        public const int CLASS_E_CLASSNOTAVAILABLE = unchecked((int)0x80040111);
    }

    [ComImport]
    [Guid("00000001-0000-0000-C000-000000000046")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IClassFactory
    {
        [PreserveSig]
        int CreateInstance(
            [MarshalAs(UnmanagedType.IUnknown)] object pUnkOuter,
            ref Guid riid,
            out IntPtr ppvObject);

        [PreserveSig]
        int LockServer([MarshalAs(UnmanagedType.Bool)] bool fLock);
    }

    [ComImport]
    [Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItem
    {
        [PreserveSig]
        int BindToHandler(
            IntPtr pbc,
            ref Guid bhid,
            ref Guid riid,
            out IntPtr ppv);

        [PreserveSig]
        int GetParent(out IShellItem ppsi);

        [PreserveSig]
        int GetDisplayName(
            uint sigdnName,
            [MarshalAs(UnmanagedType.LPWStr)] out string ppszName);

        [PreserveSig]
        int GetAttributes(
            uint sfgaoMask,
            out uint psfgaoAttribs);

        [PreserveSig]
        int Compare(
            [MarshalAs(UnmanagedType.Interface)] IShellItem psi,
            uint hint,
            out int piOrder);
    }

    [ComImport]
    [Guid("b63ea76d-1f85-456f-a19c-48159efa858b")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItemArray
    {
        [PreserveSig]
        int BindToHandler(
            IntPtr pbc,
            ref Guid bhid,
            ref Guid riid,
            out IntPtr ppvOut);

        [PreserveSig]
        int GetPropertyStore(
            int flags,
            ref Guid riid,
            out IntPtr ppv);

        [PreserveSig]
        int GetPropertyDescriptionList(
            IntPtr keyType,
            ref Guid riid,
            out IntPtr ppv);

        [PreserveSig]
        int GetAttributes(
            int AttribFlags,
            uint sfgaoMask,
            out uint psfgaoAttribs);

        [PreserveSig]
        int GetCount(out uint pdwNumItems);

        [PreserveSig]
        int GetItemAt(
            uint dwIndex,
            [MarshalAs(UnmanagedType.Interface)] out IShellItem ppsi);

        [PreserveSig]
        int EnumItems(out IntPtr ppenumShellItems);
    }

    [ComImport]
    [Guid("a08ce4d0-fa25-44ab-b57c-c7b1c323e0b9")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IExplorerCommand
    {
        [PreserveSig]
        int GetTitle(
            [In, MarshalAs(UnmanagedType.Interface)] IShellItemArray psiItemArray,
            [MarshalAs(UnmanagedType.LPWStr)] out string ppszName);

        [PreserveSig]
        int GetIcon(
            [In, MarshalAs(UnmanagedType.Interface)] IShellItemArray psiItemArray,
            [MarshalAs(UnmanagedType.LPWStr)] out string ppszIcon);

        [PreserveSig]
        int GetToolTip(
            [In, MarshalAs(UnmanagedType.Interface)] IShellItemArray psiItemArray,
            [MarshalAs(UnmanagedType.LPWStr)] out string ppszInfotip);

        [PreserveSig]
        int GetCanonicalName(out Guid pguidCommandName);

        [PreserveSig]
        int GetState(
            [In, MarshalAs(UnmanagedType.Interface)] IShellItemArray psiItemArray,
            [In, MarshalAs(UnmanagedType.Bool)] bool fOkToBeSlow,
            out uint pCmdState);

        [PreserveSig]
        int Invoke(
            [In, MarshalAs(UnmanagedType.Interface)] IShellItemArray psiItemArray,
            IntPtr pbc);

        [PreserveSig]
        int GetFlags(out uint pFlags);

        [PreserveSig]
        int EnumSubCommands([MarshalAs(UnmanagedType.Interface)] out object ppEnum);
    }

    [ComImport]
    [Guid("a88826f8-186f-4987-aade-ea0cef8fbfe8")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IEnumExplorerCommand
    {
        [PreserveSig]
        int Next(
            uint celt,
            [Out, MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.Interface, SizeParamIndex = 0)] IExplorerCommand[] pUICommand,
            out uint pceltFetched);

        [PreserveSig]
        int Skip(uint celt);

        [PreserveSig]
        int Reset();

        [PreserveSig]
        int Clone([MarshalAs(UnmanagedType.Interface)] out IEnumExplorerCommand ppenum);
    }

    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class AntigravityClassFactory : IClassFactory
    {
        private readonly Guid _clsid;

        public AntigravityClassFactory(Guid clsid)
        {
            _clsid = clsid;
        }

        public int CreateInstance(object pUnkOuter, ref Guid riid, out IntPtr ppvObject)
        {
            ppvObject = IntPtr.Zero;
            if (pUnkOuter != null)
            {
                return HResult.CLASS_E_NOAGGREGATION;
            }

            object instance;
            if (_clsid == Guids.ChatCommandClsid)
            {
                instance = new InjectInChatSubCommand();
            }
            else if (_clsid == Guids.PreviewCommandClsid)
            {
                instance = new OpenInPreviewSubCommand();
            }
            else
            {
                return HResult.CLASS_E_CLASSNOTAVAILABLE;
            }

            IntPtr unk = Marshal.GetIUnknownForObject(instance);
            try
            {
                return Marshal.QueryInterface(unk, ref riid, out ppvObject);
            }
            finally
            {
                Marshal.Release(unk);
            }
        }

        public int LockServer(bool fLock)
        {
            return HResult.S_OK;
        }
    }

    [ComVisible(true)]
    [Guid("7A9E4B21-6C3D-4F18-9A5E-2B8C1D4E3F01")]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class AntigravityExplorerCommand : IExplorerCommand
    {
        private const uint SIGDN_FILESYSPATH = 0x80058000;
        private const uint ECS_ENABLED = 0;
        private const uint ECS_HIDDEN = 2;
        private const uint ECF_DEFAULT = 0;
        private const uint ECF_HASSUBCOMMANDS = 0x001;
        private const int ASFW_ANY = -1;
        private const uint INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF;
        private const uint FILE_ATTRIBUTE_DIRECTORY = 0x00000010;
        private const uint WM_COPYDATA = 0x004A;
        private const int IPC_POLL_INTERVAL_MS = 50;
        private const int IPC_AUTOSTART_TIMEOUT_MS = 2500;
        private const string IPC_WINDOW_TITLE = "AntigravityBackOfficeAHKDaemon_IPC";

        [StructLayout(LayoutKind.Sequential)]
        private struct COPYDATASTRUCT
        {
            public IntPtr dwData;
            public uint cbData;
            public IntPtr lpData;
        }

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool AllowSetForegroundWindow(int dwProcessId);

        [DllImport("user32.dll", EntryPoint = "FindWindowW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

        [DllImport("user32.dll", EntryPoint = "SendMessageW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr SendMessageW(IntPtr hWnd, uint Msg, IntPtr wParam, ref COPYDATASTRUCT lParam);

        [DllImport("kernel32.dll", EntryPoint = "GetFileAttributesW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFileAttributesW(string lpFileName);

        private static readonly HashSet<string> SupportedExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".docx",
            ".xlsx",
            ".csv",
            ".pdf",
            ".xml",
            ".p7m",
            ".eml",
            ".ics",
            ".vcf",
            ".sqlite",
            ".db"
        };

        public int GetTitle(IShellItemArray psiItemArray, out string ppszName)
        {
            ppszName = "Antigravity";
            return HResult.S_OK;
        }

        public int GetIcon(IShellItemArray psiItemArray, out string ppszIcon)
        {
            try
            {
                string exePath = ResolveAntigravityExePath();
                if (!string.IsNullOrEmpty(exePath))
                {
                    ppszIcon = exePath + ",0";
                    return HResult.S_OK;
                }
            }
            catch (Exception ex)
            {
                ContextMenuLogger.Error("GetIcon exception: " + ex);
            }

            ppszIcon = null;
            return HResult.E_NOTIMPL;
        }

        public int GetToolTip(IShellItemArray psiItemArray, out string ppszInfotip)
        {
            ppszInfotip = "Allega in chat o apri in Anteprima Antigravity";
            return HResult.S_OK;
        }

        public int GetCanonicalName(out Guid pguidCommandName)
        {
            pguidCommandName = Guids.CanonicalName;
            return HResult.S_OK;
        }

        public int GetState(IShellItemArray psiItemArray, bool fOkToBeSlow, out uint pCmdState)
        {
            pCmdState = ECS_HIDDEN;
            try
            {
                List<string> allPaths = TryGetAllValidFileSystemPaths(psiItemArray);
                if (allPaths.Count > 0)
                {
                    pCmdState = ECS_ENABLED;
                }
            }
            catch (Exception ex)
            {
                pCmdState = ECS_HIDDEN;
                ContextMenuLogger.Error("GetState exception: " + ex);
            }

            return HResult.S_OK;
        }

        public int Invoke(IShellItemArray psiItemArray, IntPtr pbc)
        {
            return InvokeInjectInChat(psiItemArray);
        }

        public int GetFlags(out uint pFlags)
        {
            pFlags = ECF_HASSUBCOMMANDS;
            return HResult.S_OK;
        }

        public int EnumSubCommands(out object ppEnum)
        {
            IExplorerCommand[] cmds = new IExplorerCommand[]
            {
                new InjectInChatSubCommand(),
                new OpenInPreviewSubCommand()
            };
            ppEnum = new AntigravityEnumExplorerCommand(cmds);
            return HResult.S_OK;
        }

        internal static int InvokeInjectInChat(IShellItemArray psiItemArray)
        {
            try
            {
                List<string> paths = TryGetAllValidFileSystemPaths(psiItemArray);
                ContextMenuLogger.Info("InvokeInjectInChat | count=" + paths.Count);
                if (paths.Count == 0)
                {
                    return HResult.E_FAIL;
                }
                string asmDir = ContextMenuLogger.GetAssemblyDirectory();
                string payload = "INJECT_PATH|" + string.Join("\n", paths.ToArray());
                if (TrySendDaemonIpc(payload, asmDir))
                {
                    return HResult.S_OK;
                }
                return HResult.E_FAIL;
            }
            catch (Exception ex)
            {
                ContextMenuLogger.Error("InvokeInjectInChat exception: " + ex);
                return HResult.E_FAIL;
            }
        }

        internal static int InvokeOpenInPreview(IShellItemArray psiItemArray)
        {
            try
            {
                uint count = 0;
                if (psiItemArray != null)
                {
                    psiItemArray.GetCount(out count);
                }
                ContextMenuLogger.Info("InvokeOpenInPreview start | itemCount=" + count);

                string filePath = TryGetFirstSupportedFilePath(psiItemArray);
                ContextMenuLogger.Info("InvokeOpenInPreview filePath=" + (filePath ?? "<null>"));
                if (string.IsNullOrEmpty(filePath))
                {
                    ContextMenuLogger.Warn("InvokeOpenInPreview aborted: no valid supported file found.");
                    return HResult.E_FAIL;
                }

                string asmDir = ContextMenuLogger.GetAssemblyDirectory();
                if (string.IsNullOrEmpty(asmDir))
                {
                    ContextMenuLogger.Error("InvokeOpenInPreview aborted: unable to resolve assembly directory.");
                    return HResult.E_FAIL;
                }

                if (TrySendDaemonIpc("OPEN|" + filePath, asmDir))
                {
                    return HResult.S_OK;
                }

                string scriptPath = Path.GetFullPath(Path.Combine(asmDir, "..", "send_to_sidecar.ps1"));
                ContextMenuLogger.Info("InvokeOpenInPreview scriptPath=" + scriptPath);
                if (!SafeFileExists(scriptPath))
                {
                    ContextMenuLogger.Error("InvokeOpenInPreview aborted: send_to_sidecar.ps1 not found at " + scriptPath);
                    return HResult.E_FAIL;
                }

                string psExe = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.System),
                    @"WindowsPowerShell\v1.0\powershell.exe");
                if (!SafeFileExists(psExe))
                {
                    psExe = "powershell.exe";
                }

                string safeScript = EscapeArg(scriptPath);
                string safeFile = EscapeArg(filePath);

                bool allowFg = false;
                try
                {
                    allowFg = AllowSetForegroundWindow(ASFW_ANY);
                }
                catch (Exception exAllow)
                {
                    ContextMenuLogger.Warn("AllowSetForegroundWindow exception: " + exAllow.Message);
                }

                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = psExe,
                    Arguments = string.Format(
                        "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"{0}\" -FilePath \"{1}\"",
                        safeScript,
                        safeFile),
                    WorkingDirectory = Path.GetDirectoryName(scriptPath) ?? asmDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };

                int launchedPid = -1;
                using (Process proc = Process.Start(psi))
                {
                    if (proc != null)
                    {
                        launchedPid = proc.Id;
                    }
                }

                ContextMenuLogger.Info(
                    string.Format(
                        "InvokeOpenInPreview launched powershell.exe | pid={0} | allowSetForegroundWindow={1} | scriptPath={2} | filePath={3}",
                        launchedPid,
                        allowFg,
                        scriptPath,
                        filePath));

                return HResult.S_OK;
            }
            catch (Exception ex)
            {
                ContextMenuLogger.Error("InvokeOpenInPreview exception: " + ex);
                return HResult.E_FAIL;
            }
        }

        private static string ResolveDaemonAhkPath(string asmDir)
        {
            if (string.IsNullOrEmpty(asmDir))
            {
                return null;
            }

            try
            {
                DirectoryInfo current = new DirectoryInfo(Path.GetFullPath(asmDir));
                while (current != null)
                {
                    string candidate = Path.Combine(current.FullName, "ahk_suite", "backoffice_daemon.ahk");
                    if (SafeFileExists(candidate))
                    {
                        return candidate;
                    }
                    current = current.Parent;
                }
            }
            catch
            {
                // Ignore invalid path/permission issues while walking parents
            }

            return null;
        }

        private static string ResolveFromPath(string executableName)
        {
            if (string.IsNullOrEmpty(executableName))
            {
                return null;
            }

            try
            {
                string pathEnv = Environment.GetEnvironmentVariable("PATH");
                if (string.IsNullOrEmpty(pathEnv))
                {
                    return null;
                }

                string[] entries = pathEnv.Split(new[] { Path.PathSeparator }, StringSplitOptions.RemoveEmptyEntries);
                for (int i = 0; i < entries.Length; i++)
                {
                    string dir = entries[i].Trim().Trim('"');
                    if (string.IsNullOrEmpty(dir))
                    {
                        continue;
                    }

                    try
                    {
                        string candidate = Path.Combine(dir, executableName);
                        if (SafeFileExists(candidate))
                        {
                            return candidate;
                        }
                    }
                    catch
                    {
                        // Ignore malformed PATH entry
                    }
                }
            }
            catch
            {
                // Ignore PATH lookup errors
            }

            return null;
        }

        private static string TryResolveAhkFromRegistry(RegistryKey rootKey)
        {
            if (rootKey == null)
            {
                return null;
            }

            try
            {
                using (RegistryKey key = rootKey.OpenSubKey(@"SOFTWARE\AutoHotkey", false))
                {
                    if (key == null)
                    {
                        return null;
                    }

                    string installDir = key.GetValue("InstallDir") as string;
                    if (string.IsNullOrWhiteSpace(installDir))
                    {
                        return null;
                    }

                    string v2Candidate = Path.Combine(installDir, "v2", "AutoHotkey64.exe");
                    if (SafeFileExists(v2Candidate))
                    {
                        return v2Candidate;
                    }

                    string directCandidate = Path.Combine(installDir, "AutoHotkey64.exe");
                    if (SafeFileExists(directCandidate))
                    {
                        return directCandidate;
                    }
                }
            }
            catch
            {
                // Ignore registry access errors
            }

            return null;
        }

        private static string ResolveAutoHotkey64Exe()
        {
            string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            if (!string.IsNullOrEmpty(programFiles))
            {
                string pfCandidate = Path.Combine(programFiles, "AutoHotkey", "v2", "AutoHotkey64.exe");
                if (SafeFileExists(pfCandidate))
                {
                    return pfCandidate;
                }
            }

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(localAppData))
            {
                string localCandidate = Path.Combine(localAppData, "Programs", "AutoHotkey", "v2", "AutoHotkey64.exe");
                if (SafeFileExists(localCandidate))
                {
                    return localCandidate;
                }
            }

            string programFilesX86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            if (!string.IsNullOrEmpty(programFilesX86))
            {
                string x86Candidate = Path.Combine(programFilesX86, "AutoHotkey", "v2", "AutoHotkey64.exe");
                if (SafeFileExists(x86Candidate))
                {
                    return x86Candidate;
                }
            }

            string pathCandidate = ResolveFromPath("AutoHotkey64.exe");
            if (!string.IsNullOrEmpty(pathCandidate))
            {
                return pathCandidate;
            }

            string hklmCandidate = TryResolveAhkFromRegistry(Registry.LocalMachine);
            if (!string.IsNullOrEmpty(hklmCandidate))
            {
                return hklmCandidate;
            }

            string hkcuCandidate = TryResolveAhkFromRegistry(Registry.CurrentUser);
            if (!string.IsNullOrEmpty(hkcuCandidate))
            {
                return hkcuCandidate;
            }

            return null;
        }

        internal static bool TrySendDaemonIpc(string payload, string asmDir)
        {
            Stopwatch totalSw = Stopwatch.StartNew();
            string mode = "hot";

            try
            {
                IntPtr ipcHwnd = FindWindowW(null, IPC_WINDOW_TITLE);
                if (ipcHwnd == IntPtr.Zero)
                {
                    string daemonAhkPath = ResolveDaemonAhkPath(asmDir);
                    string ahkExePath = ResolveAutoHotkey64Exe();
                    bool ahkExeExists = !string.IsNullOrEmpty(ahkExePath) && SafeFileExists(ahkExePath);
                    if (!ahkExeExists || string.IsNullOrEmpty(daemonAhkPath))
                    {
                        ContextMenuLogger.Warn(string.Format(
                            "IPC fallback: missing AHK runtime or daemon script | ahkExeExists={0} | ahkExePath={1} | daemonPath={2}",
                            ahkExeExists,
                            ahkExePath ?? "<null>",
                            daemonAhkPath ?? "<null>"));
                        return false;
                    }

                    try
                    {
                        AllowSetForegroundWindow(ASFW_ANY);
                    }
                    catch (Exception exAllow)
                    {
                        ContextMenuLogger.Warn("IPC pre-autostart AllowSetForegroundWindow(-1) warning: " + exAllow.Message);
                    }

                    ProcessStartInfo daemonPsi = new ProcessStartInfo
                    {
                        FileName = ahkExePath,
                        Arguments = "\"" + daemonAhkPath + "\"",
                        WorkingDirectory = Path.GetDirectoryName(daemonAhkPath) ?? asmDir,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        WindowStyle = ProcessWindowStyle.Hidden
                    };

                    using (Process daemonProc = Process.Start(daemonPsi))
                    {
                        // Daemon stays running in background; dispose handle only.
                    }

                    mode = "cold_autostart";
                    Stopwatch waitSw = Stopwatch.StartNew();
                    while (waitSw.ElapsedMilliseconds < IPC_AUTOSTART_TIMEOUT_MS)
                    {
                        Thread.Sleep(IPC_POLL_INTERVAL_MS);
                        ipcHwnd = FindWindowW(null, IPC_WINDOW_TITLE);
                        if (ipcHwnd != IntPtr.Zero)
                        {
                            break;
                        }
                    }

                    if (ipcHwnd == IntPtr.Zero)
                    {
                        ContextMenuLogger.Warn(string.Format(
                            "IPC fallback: daemon IPC window '{0}' not found after {1}ms (daemonPath={2}).",
                            IPC_WINDOW_TITLE,
                            waitSw.ElapsedMilliseconds,
                            daemonAhkPath));
                        return false;
                    }
                }

                uint daemonPid = 0;
                GetWindowThreadProcessId(ipcHwnd, out daemonPid);

                bool allowPid = false;
                bool allowAny = false;
                try
                {
                    if (daemonPid != 0)
                    {
                        allowPid = AllowSetForegroundWindow((int)daemonPid);
                    }
                    allowAny = AllowSetForegroundWindow(ASFW_ANY);
                }
                catch (Exception exAllow)
                {
                    ContextMenuLogger.Warn("IPC AllowSetForegroundWindow warning: " + exAllow.Message);
                }

                IntPtr lpData = IntPtr.Zero;
                try
                {
                    lpData = Marshal.StringToHGlobalUni(payload);
                    COPYDATASTRUCT cds = new COPYDATASTRUCT
                    {
                        dwData = IntPtr.Zero,
                        cbData = (uint)((payload.Length + 1) * 2),
                        lpData = lpData
                    };

                    IntPtr sendResult = SendMessageW(ipcHwnd, WM_COPYDATA, IntPtr.Zero, ref cds);
                    int win32Err = Marshal.GetLastWin32Error();
                    totalSw.Stop();

                    if (sendResult != IntPtr.Zero)
                    {
                        ContextMenuLogger.Info(string.Format(
                            "IPC_OK | mode={0} | daemonPid={1} | allowPid={2} | allowAny={3} | elapsedMs={4} | sendResult={5} | payloadLen={6}",
                            mode,
                            daemonPid,
                            allowPid,
                            allowAny,
                            totalSw.ElapsedMilliseconds,
                            sendResult,
                            payload.Length));
                        return true;
                    }

                    ContextMenuLogger.Warn(string.Format(
                        "IPC fallback: SendMessageW(WM_COPYDATA) returned 0 | mode={0} | daemonPid={1} | win32Err={2} | elapsedMs={3} | payloadLen={4}",
                        mode,
                        daemonPid,
                        win32Err,
                        totalSw.ElapsedMilliseconds,
                        payload.Length));
                    return false;
                }
                finally
                {
                    if (lpData != IntPtr.Zero)
                    {
                        Marshal.FreeHGlobal(lpData);
                    }
                }
            }
            catch (Exception ex)
            {
                ContextMenuLogger.Warn(string.Format(
                    "IPC fallback: exception during daemon IPC ({0}) | mode={1} | elapsedMs={2}",
                    ex.Message,
                    mode,
                    totalSw.ElapsedMilliseconds));
                return false;
            }
        }

        private static string EscapeArg(string value)
        {
            if (string.IsNullOrEmpty(value))
            {
                return string.Empty;
            }
            string escaped = value.Replace("\"", "\\\"");
            if (escaped.EndsWith("\\", StringComparison.Ordinal))
            {
                escaped += "\\";
            }
            return escaped;
        }

        private static string ToExtendedPath(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return path;
            }
            if (path.StartsWith(@"\\?\", StringComparison.Ordinal) || path.Length < 248)
            {
                return path;
            }
            if (path.StartsWith(@"\\", StringComparison.Ordinal))
            {
                return @"\\?\UNC\" + path.Substring(2);
            }
            return @"\\?\" + path;
        }

        private static bool SafeFileExists(string path)
        {
            if (string.IsNullOrWhiteSpace(path))
            {
                return false;
            }

            try
            {
                if (path.Length < 248)
                {
                    return File.Exists(path);
                }

                uint attrs = GetFileAttributesW(ToExtendedPath(path));
                return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0;
            }
            catch
            {
                try
                {
                    uint attrs = GetFileAttributesW(ToExtendedPath(path));
                    return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0;
                }
                catch
                {
                    return false;
                }
            }
        }

        private static string SafeGetExtension(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return string.Empty;
            }
            int lastSep = path.LastIndexOfAny(new[] { '\\', '/' });
            int dot = path.LastIndexOf('.');
            if (dot <= lastSep || dot < 0 || dot == path.Length - 1)
            {
                return string.Empty;
            }
            return path.Substring(dot);
        }

        internal static string ResolveAntigravityExePath()
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(localAppData))
            {
                string[] localCandidates =
                {
                    Path.Combine(localAppData, "Programs", "antigravity", "Antigravity.exe"),
                    Path.Combine(localAppData, "Antigravity", "Antigravity.exe")
                };

                for (int i = 0; i < localCandidates.Length; i++)
                {
                    if (SafeFileExists(localCandidates[i]))
                    {
                        return localCandidates[i];
                    }
                }
            }

            string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            if (!string.IsNullOrEmpty(programFiles))
            {
                string pfCandidate = Path.Combine(programFiles, "Antigravity", "Antigravity.exe");
                if (SafeFileExists(pfCandidate))
                {
                    return pfCandidate;
                }
            }

            return ResolveFromPath("Antigravity.exe");
        }

        internal static List<string> TryGetAllValidFileSystemPaths(IShellItemArray psiItemArray)
        {
            List<string> results = new List<string>();
            if (psiItemArray == null)
            {
                return results;
            }

            uint count = 0;
            int hrCount = psiItemArray.GetCount(out count);
            if (hrCount != HResult.S_OK || count == 0)
            {
                return results;
            }

            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (uint i = 0; i < count; i++)
            {
                IShellItem item = null;
                try
                {
                    int hrItem = psiItemArray.GetItemAt(i, out item);
                    if (hrItem != HResult.S_OK || item == null)
                    {
                        continue;
                    }

                    string path = null;
                    int hrName = item.GetDisplayName(SIGDN_FILESYSPATH, out path);
                    if (hrName != HResult.S_OK || string.IsNullOrEmpty(path))
                    {
                        continue;
                    }

                    if (seen.Add(path))
                    {
                        results.Add(path);
                    }
                }
                catch
                {
                }
                finally
                {
                    if (item != null && Marshal.IsComObject(item))
                    {
                        Marshal.ReleaseComObject(item);
                    }
                }
            }

            return results;
        }

        internal static string TryGetFirstSupportedFilePath(IShellItemArray psiItemArray)
        {
            if (psiItemArray == null)
            {
                return null;
            }

            uint count = 0;
            int hrCount = psiItemArray.GetCount(out count);
            if (hrCount != HResult.S_OK || count == 0)
            {
                return null;
            }

            for (uint i = 0; i < count; i++)
            {
                IShellItem item = null;
                try
                {
                    int hrItem = psiItemArray.GetItemAt(i, out item);
                    if (hrItem != HResult.S_OK || item == null)
                    {
                        continue;
                    }

                    string path = null;
                    int hrName = item.GetDisplayName(SIGDN_FILESYSPATH, out path);
                    if (hrName != HResult.S_OK || string.IsNullOrEmpty(path))
                    {
                        continue;
                    }

                    string ext = SafeGetExtension(path);
                    if (string.IsNullOrEmpty(ext) || !SupportedExtensions.Contains(ext))
                    {
                        continue;
                    }

                    if (SafeFileExists(path))
                    {
                        return path;
                    }
                }
                catch
                {
                    // Continue scanning remaining selected items
                }
                finally
                {
                    if (item != null && Marshal.IsComObject(item))
                    {
                        Marshal.ReleaseComObject(item);
                    }
                }
            }

            return null;
        }
    }

    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class AntigravityEnumExplorerCommand : IEnumExplorerCommand
    {
        private readonly IExplorerCommand[] _commands;
        private int _index;

        public AntigravityEnumExplorerCommand(IExplorerCommand[] commands)
        {
            _commands = commands ?? new IExplorerCommand[0];
            _index = 0;
        }

        public int Next(uint celt, IExplorerCommand[] pUICommand, out uint pceltFetched)
        {
            pceltFetched = 0;
            if (pUICommand == null || celt == 0)
            {
                return HResult.S_FALSE;
            }

            uint fetched = 0;
            while (fetched < celt && _index < _commands.Length)
            {
                pUICommand[fetched] = _commands[_index];
                fetched++;
                _index++;
            }

            pceltFetched = fetched;
            return (fetched == celt) ? HResult.S_OK : HResult.S_FALSE;
        }

        public int Skip(uint celt)
        {
            _index += (int)celt;
            return (_index <= _commands.Length) ? HResult.S_OK : HResult.S_FALSE;
        }

        public int Reset()
        {
            _index = 0;
            return HResult.S_OK;
        }

        public int Clone(out IEnumExplorerCommand ppenum)
        {
            ppenum = new AntigravityEnumExplorerCommand(_commands) { _index = _index };
            return HResult.S_OK;
        }
    }

    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class InjectInChatSubCommand : IExplorerCommand
    {
        public int GetTitle(IShellItemArray psiItemArray, out string ppszName)
        {
            ppszName = "Allega in chat Antigravity";
            return HResult.S_OK;
        }

        public int GetIcon(IShellItemArray psiItemArray, out string ppszIcon)
        {
            string exePath = AntigravityExplorerCommand.ResolveAntigravityExePath();
            if (!string.IsNullOrEmpty(exePath))
            {
                ppszIcon = exePath + ",0";
                return HResult.S_OK;
            }
            ppszIcon = null;
            return HResult.E_NOTIMPL;
        }

        public int GetToolTip(IShellItemArray psiItemArray, out string ppszInfotip)
        {
            ppszInfotip = "Inserisce i percorsi selezionati nella chat di Antigravity (senza upload, anche >20 MB e cartelle)";
            return HResult.S_OK;
        }

        public int GetCanonicalName(out Guid pguidCommandName)
        {
            pguidCommandName = Guids.InjectChatCanonicalName;
            return HResult.S_OK;
        }

        public int GetState(IShellItemArray psiItemArray, bool fOkToBeSlow, out uint pCmdState)
        {
            pCmdState = (AntigravityExplorerCommand.TryGetAllValidFileSystemPaths(psiItemArray).Count > 0) ? 0u : 2u;
            return HResult.S_OK;
        }

        public int Invoke(IShellItemArray psiItemArray, IntPtr pbc)
        {
            return AntigravityExplorerCommand.InvokeInjectInChat(psiItemArray);
        }

        public int GetFlags(out uint pFlags)
        {
            pFlags = 0;
            return HResult.S_OK;
        }

        public int EnumSubCommands(out object ppEnum)
        {
            ppEnum = null;
            return HResult.E_NOTIMPL;
        }
    }

    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class OpenInPreviewSubCommand : IExplorerCommand
    {
        public int GetTitle(IShellItemArray psiItemArray, out string ppszName)
        {
            ppszName = "Apri in Anteprima Antigravity";
            return HResult.S_OK;
        }

        public int GetIcon(IShellItemArray psiItemArray, out string ppszIcon)
        {
            string exePath = AntigravityExplorerCommand.ResolveAntigravityExePath();
            if (!string.IsNullOrEmpty(exePath))
            {
                ppszIcon = exePath + ",0";
                return HResult.S_OK;
            }
            ppszIcon = null;
            return HResult.E_NOTIMPL;
        }

        public int GetToolTip(IShellItemArray psiItemArray, out string ppszInfotip)
        {
            ppszInfotip = "Apri il documento nella Finestra di anteprima in Antigravity";
            return HResult.S_OK;
        }

        public int GetCanonicalName(out Guid pguidCommandName)
        {
            pguidCommandName = Guids.OpenPreviewCanonicalName;
            return HResult.S_OK;
        }

        public int GetState(IShellItemArray psiItemArray, bool fOkToBeSlow, out uint pCmdState)
        {
            string fp = AntigravityExplorerCommand.TryGetFirstSupportedFilePath(psiItemArray);
            pCmdState = !string.IsNullOrEmpty(fp) ? 0u : 2u;
            return HResult.S_OK;
        }

        public int Invoke(IShellItemArray psiItemArray, IntPtr pbc)
        {
            return AntigravityExplorerCommand.InvokeOpenInPreview(psiItemArray);
        }

        public int GetFlags(out uint pFlags)
        {
            pFlags = 0;
            return HResult.S_OK;
        }

        public int EnumSubCommands(out object ppEnum)
        {
            ppEnum = null;
            return HResult.E_NOTIMPL;
        }
    }

    public static class ComEntry
    {
        public static int DllGetClassObject(IntPtr rclsidPtr, IntPtr riidPtr, IntPtr ppvPtr)
        {
            if (ppvPtr == IntPtr.Zero)
            {
                return HResult.E_POINTER;
            }

            Marshal.WriteIntPtr(ppvPtr, IntPtr.Zero);

            if (rclsidPtr == IntPtr.Zero || riidPtr == IntPtr.Zero)
            {
                return HResult.E_POINTER;
            }

            try
            {
                Guid rclsid = (Guid)Marshal.PtrToStructure(rclsidPtr, typeof(Guid));
                Guid riid = (Guid)Marshal.PtrToStructure(riidPtr, typeof(Guid));

                if (rclsid != Guids.ChatCommandClsid && rclsid != Guids.PreviewCommandClsid)
                {
                    return HResult.CLASS_E_CLASSNOTAVAILABLE;
                }

                AntigravityClassFactory factory = new AntigravityClassFactory(rclsid);
                IntPtr unk = Marshal.GetIUnknownForObject(factory);
                try
                {
                    IntPtr outPtr = IntPtr.Zero;
                    int hr = Marshal.QueryInterface(unk, ref riid, out outPtr);
                    Marshal.WriteIntPtr(ppvPtr, outPtr);
                    return hr;
                }
                finally
                {
                    Marshal.Release(unk);
                }
            }
            catch (Exception ex)
            {
                ContextMenuLogger.Error("DllGetClassObject exception: " + ex);
                return HResult.E_FAIL;
            }
        }

        public static int DllCanUnloadNow()
        {
            return HResult.S_FALSE;
        }
    }
}
