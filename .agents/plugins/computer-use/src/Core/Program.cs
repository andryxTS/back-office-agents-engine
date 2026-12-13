// ============================================================================
// Module 1/9: Core/Program.cs
// CLI Entry Point, NDJSON Request Loop (Stdio & Named Pipe PiP) & Snapshot Cache
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.IO.Pipes;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

using Windows.Foundation;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;
using Windows.Storage.Streams;

namespace Antigravity.ComputerUse
{
    internal static class Program
    {
        private static string _dpiAwarenessLevel = "unknown";

        private const int WTS_CURRENT_SESSION = -1;
        private const int WTS_CLIENT_PROTOCOL_TYPE = 16;

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSGetChildSessionId(out uint pSessionId);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSIsChildSessionsEnabled([MarshalAs(UnmanagedType.Bool)] out bool pbEnabled);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool WTSQuerySessionInformation(
            IntPtr hServer,
            int sessionId,
            int wtsInfoClass,
            out IntPtr ppBuffer,
            out uint pBytesReturned
        );

        [DllImport("wtsapi32.dll")]
        private static extern void WTSFreeMemory(IntPtr pMemory);

        [DllImport("kernel32.dll")]
        private static extern uint WTSGetActiveConsoleSessionId();

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetConsoleWindow();

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        public static string DpiAwarenessLevel
        {
            get { return _dpiAwarenessLevel; }
        }

        private static string InitProcessDpiAwareness()
        {
            try
            {
                if (NativeMethods.SetProcessDpiAwarenessContext(NativeMethods.DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
                {
                    return "per_monitor_v2";
                }
            }
            catch (EntryPointNotFoundException)
            {
            }
            catch (DllNotFoundException)
            {
            }
            catch
            {
            }

            try
            {
                int hr = NativeMethods.SetProcessDpiAwareness(NativeMethods.PROCESS_PER_MONITOR_DPI_AWARE);
                if (hr == 0 || hr == unchecked((int)0x80070005))
                {
                    return "per_monitor_v1";
                }
            }
            catch (EntryPointNotFoundException)
            {
            }
            catch (DllNotFoundException)
            {
            }
            catch
            {
            }

            try
            {
                if (NativeMethods.SetProcessDPIAware())
                {
                    return "system";
                }
            }
            catch (EntryPointNotFoundException)
            {
            }
            catch (DllNotFoundException)
            {
            }
            catch
            {
            }

            return "unaware";
        }

        private static ushort GetCurrentSessionProtocolType()
        {
            IntPtr buf = IntPtr.Zero;
            uint bytes = 0;
            try
            {
                if (WTSQuerySessionInformation(IntPtr.Zero, WTS_CURRENT_SESSION, WTS_CLIENT_PROTOCOL_TYPE, out buf, out bytes)
                    && buf != IntPtr.Zero && bytes >= 2)
                {
                    return (ushort)Marshal.ReadInt16(buf);
                }
            }
            catch
            {
            }
            finally
            {
                if (buf != IntPtr.Zero)
                {
                    try { WTSFreeMemory(buf); } catch { }
                }
            }
            return 0;
        }

        private static bool IsRunningInChildSession()
        {
            uint currentSessionId = (uint)Process.GetCurrentProcess().SessionId;
            if (currentSessionId == 0)
            {
                return false;
            }

            uint childSessionId = 0;
            bool gotChild = false;
            try
            {
                gotChild = WTSGetChildSessionId(out childSessionId);
            }
            catch
            {
                gotChild = false;
            }

            if (gotChild && childSessionId != 0 && childSessionId != uint.MaxValue)
            {
                return currentSessionId == childSessionId;
            }

            // On Windows 10/11, WTSGetChildSessionId invoked from INSIDE a child session can
            // return FALSE or (ULONG)-1 because a child session has no child of its own.
            // Confirm via Child Sessions enabled + non-console session + RDP protocol + PiPHost in another session.
            bool childEnabled = false;
            try
            {
                if (!WTSIsChildSessionsEnabled(out childEnabled) || !childEnabled)
                {
                    return false;
                }
            }
            catch
            {
                return false;
            }

            try
            {
                uint activeConsoleId = WTSGetActiveConsoleSessionId();
                if (activeConsoleId != uint.MaxValue && currentSessionId == activeConsoleId)
                {
                    return false;
                }
            }
            catch
            {
            }

            if (GetCurrentSessionProtocolType() != 2)
            {
                return false;
            }

            try
            {
                Process[] hosts = Process.GetProcessesByName("PiPHost");
                for (int i = 0; i < hosts.Length; i++)
                {
                    try
                    {
                        if ((uint)hosts[i].SessionId != currentSessionId)
                        {
                            return true;
                        }
                    }
                    finally
                    {
                        hosts[i].Dispose();
                    }
                }
            }
            catch
            {
            }

            return false;
        }

        private static bool IsMutatingCommand(string command, Dictionary<string, object> parameters)
        {
            if (string.IsNullOrEmpty(command))
            {
                return false;
            }
            string cmd = command.Trim().ToLowerInvariant();
            if (cmd == "cu_run" ||
                cmd == "run" ||
                cmd == "cu_action" ||
                cmd == "cu_batch" ||
                cmd == "cu_physical_click" ||
                cmd == "cu_physical_type" ||
                cmd == "cu_watch_react")
            {
                return true;
            }
            if (cmd == "cu_script")
            {
                string mode = "";
                if (parameters != null && parameters.ContainsKey("mode") && parameters["mode"] != null)
                {
                    mode = parameters["mode"].ToString().Trim().ToLowerInvariant();
                }
                return mode != "com_discover" && mode != "recipe_help";
            }
            return false;
        }

        private static PipeSecurity BuildCurrentUserPipeSecurity()
        {
            PipeSecurity ps = new PipeSecurity();
            SecurityIdentifier currentUserSid = WindowsIdentity.GetCurrent().User;
            if (currentUserSid != null)
            {
                ps.AddAccessRule(new PipeAccessRule(
                    currentUserSid,
                    PipeAccessRights.FullControl,
                    AccessControlType.Allow
                ));
            }
            return ps;
        }

        private static bool ProcessRequestLine(
            string rawLine,
            WorkerEngine engine,
            JavaScriptSerializer serializer,
            TextWriter outputWriter,
            bool isPipeMode,
            string pauseFlagPath
        )
        {
            string line = rawLine;
            if (line.Length > 0 && line[0] == '\uFEFF')
            {
                line = line.Substring(1);
            }
            line = line.Trim();
            if (line.Length == 0)
            {
                return false;
            }

            object reqId = null;
            Dictionary<string, object> resp = new Dictionary<string, object>();

            try
            {
                Dictionary<string, object> req = serializer.Deserialize<Dictionary<string, object>>(line);
                if (req == null)
                {
                    return false;
                }
                if (req.ContainsKey("id"))
                {
                    reqId = req["id"];
                }
                string command = req.ContainsKey("command") && req["command"] != null
                    ? req["command"].ToString()
                    : "";
                Dictionary<string, object> parameters = null;
                if (req.ContainsKey("params") && req["params"] is Dictionary<string, object>)
                {
                    parameters = (Dictionary<string, object>)req["params"];
                }
                if (parameters == null)
                {
                    parameters = new Dictionary<string, object>();
                }

                if (command == "shutdown")
                {
                    return true;
                }

                if (isPipeMode &&
                    !string.IsNullOrEmpty(pauseFlagPath) &&
                    IsMutatingCommand(command, parameters) &&
                    File.Exists(pauseFlagPath))
                {
                    Dictionary<string, object> pausedResult = new Dictionary<string, object>();
                    pausedResult["ok"] = false;
                    pausedResult["error"] = "PiP session paused by user.";
                    pausedResult["error_code"] = "PIP_PAUSED_BY_USER";
                    pausedResult["recovery_hint"] = "L'utente ha messo in pausa l'AI nella finestra PiP per lavorare a 4 mani. Attendi che clicchi 'Riprendi AI' prima di riprovare.";

                    resp["id"] = reqId;
                    resp["result"] = pausedResult;
                }
                else
                {
                    Dictionary<string, object> result = engine.ExecuteCommand(command, parameters);
                    resp["id"] = reqId;
                    resp["result"] = result;
                }
            }
            catch (Exception ex)
            {
                Dictionary<string, object> errResult = new Dictionary<string, object>();
                errResult["ok"] = false;
                errResult["error_code"] = "INTERNAL_WORKER_ERROR";
                errResult["error"] = !string.IsNullOrEmpty(ex.Message) ? ex.Message : "Unexpected worker error.";
                errResult["recovery_hint"] = "Errore interno nel worker; verifica i parametri o esegui cu_observe per aggiornare lo stato finestre.";

                resp["id"] = reqId;
                resp["result"] = errResult;
            }

            outputWriter.WriteLine(serializer.Serialize(resp));
            outputWriter.Flush();
            return false;
        }

        private static void RunPipeServerLoop(
            string pipeName,
            string pauseFlagPath,
            WorkerEngine engine,
            JavaScriptSerializer serializer
        )
        {
            if (pipeName.StartsWith(@"\\.\pipe\", StringComparison.OrdinalIgnoreCase))
            {
                pipeName = pipeName.Substring(9);
            }

            bool createdNewMutex = true;
            Mutex instanceMutex = null;
            try
            {
                string safeMutexName = "Local\\Antigravity_CuPip_" + Regex.Replace(pipeName, "[^A-Za-z0-9_\\-]", "_");
                instanceMutex = new Mutex(true, safeMutexName, out createdNewMutex);
                if (!createdNewMutex)
                {
                    return;
                }
            }
            catch
            {
            }

            try
            {
                PipeSecurity pipeSecurity = BuildCurrentUserPipeSecurity();
                bool shutdownRequested = false;

                while (!shutdownRequested)
                {
                    try
                    {
                        using (NamedPipeServerStream pipeServer = new NamedPipeServerStream(
                            pipeName,
                            PipeDirection.InOut,
                            4,
                            PipeTransmissionMode.Byte,
                            PipeOptions.None,
                            65536,
                            65536,
                            pipeSecurity))
                        {
                            pipeServer.WaitForConnection();

                            StreamReader reader = new StreamReader(pipeServer, new UTF8Encoding(false));
                            StreamWriter writer = new StreamWriter(pipeServer, new UTF8Encoding(false));
                            writer.NewLine = "\n";
                            writer.AutoFlush = true;

                            string line;
                            while ((line = reader.ReadLine()) != null)
                            {
                                if (ProcessRequestLine(line, engine, serializer, writer, true, pauseFlagPath))
                                {
                                    shutdownRequested = true;
                                    break;
                                }
                            }
                        }
                    }
                    catch (IOException)
                    {
                        // Client disconnected abruptly; recycle server and wait for next connection
                        Thread.Sleep(50);
                    }
                    catch (Exception ex)
                    {
                        try { Console.Error.WriteLine("[ComputerUseWorker] Pipe server error: " + ex.Message); } catch { }
                        Thread.Sleep(250);
                    }
                }
            }
            finally
            {
                if (instanceMutex != null)
                {
                    try
                    {
                        if (createdNewMutex)
                        {
                            instanceMutex.ReleaseMutex();
                        }
                    }
                    catch
                    {
                    }
                    try { instanceMutex.Dispose(); } catch { }
                }
            }
        }

        private static void Main(string[] args)
        {
            string pipeName = null;
            bool onlyChildSession = false;
            string pauseFlagPath = null;

            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string arg = args[i];
                    if (string.Equals(arg, "--pipe", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        pipeName = args[++i];
                    }
                    else if (string.Equals(arg, "--only-child-session", StringComparison.OrdinalIgnoreCase))
                    {
                        onlyChildSession = true;
                    }
                    else if (string.Equals(arg, "--pause-flag", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        pauseFlagPath = args[++i];
                    }
                }
            }

            if (onlyChildSession && !IsRunningInChildSession())
            {
                return;
            }

            bool isPipeMode = !string.IsNullOrEmpty(pipeName);

            if (isPipeMode)
            {
                try
                {
                    IntPtr consoleHwnd = GetConsoleWindow();
                    if (consoleHwnd != IntPtr.Zero)
                    {
                        ShowWindow(consoleHwnd, 0);
                    }
                }
                catch
                {
                }
            }

            try
            {
                Console.InputEncoding = new UTF8Encoding(false);
                Console.OutputEncoding = new UTF8Encoding(false);
            }
            catch
            {
            }

            _dpiAwarenessLevel = InitProcessDpiAwareness();

            WorkerEngine engine = null;
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            serializer.MaxJsonLength = int.MaxValue;
            serializer.RecursionLimit = 64;

            try
            {
                engine = new WorkerEngine();
            }
            catch (Exception ex)
            {
                try { Console.Error.WriteLine("[ComputerUseWorker] Fatal init error: " + ex.ToString()); } catch { }
                Environment.Exit(1);
                return;
            }

            if (isPipeMode)
            {
                RunPipeServerLoop(pipeName, pauseFlagPath, engine, serializer);
            }
            else
            {
                string line;
                while ((line = Console.ReadLine()) != null)
                {
                    if (ProcessRequestLine(line, engine, serializer, Console.Out, false, null))
                    {
                        engine.Dispose();
                        engine = null;
                        break;
                    }
                }
            }

            if (engine != null)
            {
                engine.Dispose();
            }
        }
    }


    // ========================================================================
    // Snapshot Cache Management (LRU Max 5 Snapshots, Explicit COM Release)
    // ========================================================================
    internal sealed class CachedElementEntry
    {
        public string RefId;
        public string SemanticKey;
        public string LegacyKey;
        public int SnapshotId;
        public int NodeIndex;
        public IntPtr ElementPtr;
        public IntPtr WindowHwnd;
        public IntPtr NativeHwnd;
        public string Role;
        public string Name;
        public string AutomationId;
        public string ClassName;
        public string NameSlug;
        public string AutoIdSlug;
    }

    internal sealed class SnapshotSession : IDisposable
    {
        public int SnapshotId;
        public IntPtr WindowHwnd;
        public uint WindowPid;
        public bool OnlyInteractive;
        public bool Compact;
        public DateTime CreatedUtc;
        public List<CachedElementEntry> Entries = new List<CachedElementEntry>();
        public Dictionary<string, CachedElementEntry> Elements = new Dictionary<string, CachedElementEntry>(StringComparer.OrdinalIgnoreCase);
        public Dictionary<string, int> UsedSemanticKeys = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        public Dictionary<string, int> AnonPrefixCounters = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);

        public void Dispose()
        {
            for (int i = 0; i < Entries.Count; i++)
            {
                CachedElementEntry entry = Entries[i];
                if (entry != null && entry.ElementPtr != IntPtr.Zero)
                {
                    UiaCom.SafeRelease(ref entry.ElementPtr);
                }
            }
            Entries.Clear();
            Elements.Clear();
            UsedSemanticKeys.Clear();
            AnonPrefixCounters.Clear();
        }
    }

}
