// ============================================================================
// WP4: Scripting/ComScriptEngine.cs
// Livello Zero COM Nativo Windows (ROT/Office/Adobe JSX/DeepLink/Recipes/Eval)
// Pure C# 5 / .NET Framework 4.0 x64 - Zero PIA / Zero dynamic / STA-Safe
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace Antigravity.ComputerUse
{
    internal sealed class ComScriptEngine : IDisposable
    {
        private static readonly CultureInfo ComCulture = CultureInfo.GetCultureInfo("en-US");
        private readonly PersistentPowerShellRunner _persistentPsRunner = new PersistentPowerShellRunner();
        private FocusTelemetry _focusTelemetry = null;
        private Func<bool> _isPanicStopFn = null;
        private WaitHandle _stopEvent = null;

        private static readonly Regex InlineComProgIdRegex = new Regex(
            "(?:New-Object\\s+-ComObject\\s+['\"]?([A-Za-z0-9._-]+)|GetActiveObject\\(\\s*['\"]([A-Za-z0-9._-]+)['\"])",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        public void SetFocusTelemetry(FocusTelemetry focusTelemetry)
        {
            _focusTelemetry = focusTelemetry;
        }

        public void SetPanicControl(Func<bool> isPanicStopFn, WaitHandle stopEvent)
        {
            _isPanicStopFn = isPanicStopFn;
            _stopEvent = stopEvent;
        }

        private bool IsPanicStopRequested()
        {
            if (_isPanicStopFn != null)
            {
                try
                {
                    if (_isPanicStopFn()) return true;
                }
                catch
                {
                }
            }
            if (_stopEvent != null)
            {
                try
                {
                    if (_stopEvent.WaitOne(0)) return true;
                }
                catch
                {
                }
            }
            return false;
        }

        private static Dictionary<string, object> BuildPanicAbortedResponse(string mode, long durationMs)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            res["mode"] = mode ?? "";
            res["error_code"] = "PANIC_STOP_ABORTED";
            res["status"] = "aborted";
            res["stopped_by_user"] = true;
            res["cancelled"] = true;
            res["reason"] = "PANIC_STOP_TRIGGERED";
            res["error"] = "Script execution aborted immediately by Panic/Stop safety system.";
            res["recovery_hint"] = "Operazione interrotta dall'utente (Panic Stop): attendi nuove istruzioni prima di riprendere.";
            res["duration_ms"] = durationMs;
            return res;
        }

        internal static string ExtractInlineProgIdFromScript(string code)
        {
            if (string.IsNullOrEmpty(code)) return "";
            Match m = InlineComProgIdRegex.Match(code);
            if (!m.Success) return "";
            string candidate = m.Groups[1].Success ? m.Groups[1].Value : (m.Groups[2].Success ? m.Groups[2].Value : "");
            candidate = (candidate ?? "").Trim().Trim('\'', '"');
            return ProgIdRegex.IsMatch(candidate) ? candidate : "";
        }

        private void BeginComOperationGuard(string progId, int timeoutMs, out bool isColdStart, out bool registeredByMe)
        {
            isColdStart = false;
            registeredByMe = false;
            if (_focusTelemetry == null || string.IsNullOrWhiteSpace(progId))
            {
                return;
            }

            string expectedProc = ResolveLaunchExeHintForProgId(progId);
            if (string.IsNullOrEmpty(expectedProc) || expectedProc.StartsWith("<", StringComparison.Ordinal))
            {
                return;
            }

            object activeObj = null;
            try
            {
                activeObj = Marshal.GetActiveObject(progId);
            }
            catch
            {
                activeObj = null;
            }
            finally
            {
                if (activeObj != null)
                {
                    SafeReleaseCom(activeObj);
                }
            }

            isColdStart = (activeObj == null);
            IntPtr userFg = NativeMethods.GetForegroundWindow();
            if (userFg == IntPtr.Zero || !NativeMethods.IsWindow(userFg))
            {
                return;
            }

            if (isColdStart)
            {
                _focusTelemetry.RegisterLaunchBackgroundGuard(0, expectedProc, userFg, 25000);
                registeredByMe = true;
            }
            else if (!_focusTelemetry.IsLaunchBackgroundGuardActive)
            {
                int ttlMs = Math.Min(Math.Max(timeoutMs + 2000, 10000), 60000);
                _focusTelemetry.RegisterLaunchBackgroundGuard(0, expectedProc, userFg, ttlMs);
                registeredByMe = true;
            }
        }

        private void EndComOperationGuard(bool isColdStart, bool registeredByMe, bool operationSucceeded)
        {
            if (!registeredByMe || _focusTelemetry == null)
            {
                return;
            }
            if (!isColdStart || !operationSucceeded)
            {
                _focusTelemetry.ClearLaunchBackgroundGuard();
            }
        }

        public void Dispose()
        {
            try
            {
                _persistentPsRunner.Dispose();
            }
            catch
            {
            }
        }

        [DllImport("ole32.dll")]
        private static extern int GetRunningObjectTable(uint reserved, out IRunningObjectTable pprot);

        [DllImport("ole32.dll")]
        private static extern int CreateBindCtx(uint reserved, out IBindCtx ppbc);

        private static readonly string[] DiscoverProbeProgIds = new string[]
        {
            "Excel.Application",
            "Word.Application",
            "PowerPoint.Application",
            "Photoshop.Application",
            "Illustrator.Application",
            "InDesign.Application",
            "Outlook.Application",
            "AcroExch.App"
        };

        private static readonly Regex RecipeNameRegex = new Regex("^[a-zA-Z0-9_-]{1,64}$", RegexOptions.CultureInvariant);
        private static readonly Regex ProgIdRegex = new Regex("^[a-zA-Z0-9._-]{2,120}$", RegexOptions.CultureInvariant);

        private static readonly Dictionary<string, string> RecipeNameAliases = CreateRecipeNameAliases();

        private static Dictionary<string, string> CreateRecipeNameAliases()
        {
            Dictionary<string, string> map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string[] italianErpAliases = new string[]
            {
                "teamsystem",
                "team_system",
                "gamma",
                "alyante",
                "zucchetti",
                "adhoc",
                "ad_hoc",
                "infinity",
                "mago",
                "mago4",
                "danea",
                "easyfatt",
                "mexal",
                "passepartout",
                "buffetti",
                "fattureincloud",
                "fatture_in_cloud",
                "gestionale",
                "gestionali",
                "erp"
            };
            for (int i = 0; i < italianErpAliases.Length; i++)
            {
                map[italianErpAliases[i]] = "gestionali_pmi_italia";
            }
            return map;
        }

        private sealed class BlockedPatternRule
        {
            public readonly string Label;
            public readonly Regex Pattern;

            public BlockedPatternRule(string label, string pattern)
            {
                Label = label;
                Pattern = new Regex(pattern, RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
            }
        }

        private static readonly BlockedPatternRule[] ComEvalBlockedRules = new BlockedPatternRule[]
        {
            new BlockedPatternRule("Invoke-WebRequest", "Invoke-WebRequest"),
            new BlockedPatternRule("Invoke-RestMethod", "Invoke-RestMethod"),
            new BlockedPatternRule("iwr", "\\biwr\\b"),
            new BlockedPatternRule("irm", "\\birm\\b"),
            new BlockedPatternRule("curl", "\\bcurl\\b"),
            new BlockedPatternRule("wget", "\\bwget\\b"),
            new BlockedPatternRule("DownloadString", "DownloadString"),
            new BlockedPatternRule("DownloadFile", "DownloadFile"),
            new BlockedPatternRule("Net.WebClient", "Net\\.WebClient"),
            new BlockedPatternRule("Start-BitsTransfer", "Start-BitsTransfer"),
            new BlockedPatternRule("Remove-Item", "Remove-Item"),
            new BlockedPatternRule("rm -", "\\brm\\s+-"),
            new BlockedPatternRule("Format-Volume", "Format-Volume"),
            new BlockedPatternRule("reg delete", "reg\\s+delete"),
            new BlockedPatternRule("net user", "net\\s+user"),
            new BlockedPatternRule("Set-MpPreference", "Set-MpPreference"),
            new BlockedPatternRule("Add-MpPreference", "Add-MpPreference"),
            new BlockedPatternRule("-EncodedCommand", "-EncodedCommand"),
            new BlockedPatternRule("-enc", "-enc\\b"),
            new BlockedPatternRule("Invoke-Expression", "Invoke-Expression"),
            new BlockedPatternRule("iex", "\\biex\\b")
        };

        public Dictionary<string, object> Execute(Dictionary<string, object> p)
        {
            if (p == null)
            {
                p = new Dictionary<string, object>();
            }

            string mode = GetString(p, "mode", "com_discover").Trim().ToLowerInvariant();
            if (mode.Length == 0)
            {
                mode = "com_discover";
            }

            switch (mode)
            {
                case "com_discover":
                    return HandleComDiscover(p);
                case "office_live":
                    return HandleOfficeLive(p);
                case "adobe_jsx":
                    return HandleAdobeJsx(p);
                case "deeplink":
                    return HandleDeepLink(p);
                case "recipe_help":
                    return HandleRecipeHelp(p);
                case "com_inspect":
                    return HandleComInspect(p);
                case "com_eval":
                    return HandleComEval(p);
                default:
                    return BuildError(
                        mode,
                        "INVALID_SCRIPT_MODE",
                        "Unsupported cu_script mode: '" + mode + "'.",
                        "Usa mode: 'com_discover' | 'office_live' | 'adobe_jsx' | 'deeplink' | 'recipe_help' | 'com_inspect' | 'com_eval'.");
            }
        }

        // ====================================================================
        // A. mode: "com_discover" (Default, Read-Only, Zero Focus Steal)
        // ====================================================================
        private Dictionary<string, object> HandleComDiscover(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            int timeoutMs = ClampInt(GetInt(p, "timeout_ms", 8000), 1000, 20000);

            List<string> activeServers = new List<string>();
            List<string> rotDocuments = new List<string>();

            Exception staEx;
            bool completed = RunInStaWithTimeout(delegate()
            {
                EnumerateRotDocuments(rotDocuments, 30);

                for (int i = 0; i < DiscoverProbeProgIds.Length; i++)
                {
                    string progId = DiscoverProbeProgIds[i];
                    object obj = null;
                    try
                    {
                        obj = Marshal.GetActiveObject(progId);
                        if (obj != null)
                        {
                            activeServers.Add(progId);
                        }
                    }
                    catch
                    {
                    }
                    finally
                    {
                        SafeReleaseCom(obj);
                    }
                }
            }, timeoutMs, out staEx);

            if (!activeServers.Contains("Shell.Application"))
            {
                activeServers.Add("Shell.Application");
            }

            List<string> deeplinkApps = DetectActiveDeepLinkApps();

            bool recipesDirFound;
            Dictionary<string, RecipeDescriptor> mergedRecipes = LoadAllMergedRecipes(out recipesDirFound);
            List<string> availableRecipes = GetSortedRecipeNames(mergedRecipes);
            List<string> suggestedRecipes = BuildSuggestedRecipes(activeServers, deeplinkApps, availableRecipes);

            sw.Stop();

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = completed;
            res["mode"] = "com_discover";
            res["active_com_servers"] = activeServers;
            res["rot_documents"] = rotDocuments;
            res["deeplink_apps"] = deeplinkApps;
            res["available_recipes"] = availableRecipes;
            res["suggested_recipes"] = suggestedRecipes;
            res["recipes_dir_found"] = recipesDirFound;
            string quickHint = BuildComDiscoverQuickHint(activeServers, suggestedRecipes);
            if (!string.IsNullOrEmpty(quickHint))
            {
                res["quick_hint"] = quickHint;
            }
            res["duration_ms"] = sw.ElapsedMilliseconds;

            if (!completed)
            {
                res["error_code"] = "COM_TIMEOUT";
                res["error"] = "COM discovery timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.";
                res["recovery_hint"] = "Un'applicazione COM potrebbe avere una finestra modale aperta; chiudila o riprova con timeout_ms maggiore.";
            }

            return res;
        }

        private static string BuildComDiscoverQuickHint(List<string> activeServers, List<string> suggestedRecipes)
        {
            if (activeServers == null || activeServers.Count == 0) return null;
            string singleNonShell = null;
            int nonShellCount = 0;
            for (int i = 0; i < activeServers.Count; i++)
            {
                string srv = activeServers[i];
                if (string.IsNullOrEmpty(srv)) continue;
                if (string.Equals(srv, "Shell.Application", StringComparison.OrdinalIgnoreCase)) continue;
                singleNonShell = srv;
                nonShellCount++;
                if (nonShellCount > 1) return null;
            }

            if (nonShellCount != 1 || string.IsNullOrEmpty(singleNonShell)) return null;

            string recipeHint = (suggestedRecipes != null && suggestedRecipes.Count > 0 && !string.IsNullOrEmpty(suggestedRecipes[0]))
                ? (" or mode:'recipe_help', name:'" + suggestedRecipes[0] + "'")
                : "";

            string lower = singleNonShell.ToLowerInvariant();
            if (lower == "photoshop.application")
            {
                return "Photoshop active: use cu_script(mode:'adobe_jsx', app:'photoshop', code:'...', export_jpg_path:'...')" + recipeHint + ".";
            }
            if (lower == "illustrator.application")
            {
                return "Illustrator active: use cu_script(mode:'adobe_jsx', app:'illustrator', code:'...')" + recipeHint + ".";
            }
            if (lower == "excel.application")
            {
                return "Excel active: use cu_script(mode:'office_live', app:'excel', op:'info'|'read_range'|'write_cell')" + recipeHint + ".";
            }
            if (lower == "word.application")
            {
                return "Word active: use cu_script(mode:'office_live', app:'word', op:'info'|'read_text'|'append_paragraph')" + recipeHint + ".";
            }
            if (lower == "powerpoint.application")
            {
                return "PowerPoint active: use cu_script(mode:'office_live', app:'powerpoint', op:'info'|'read_slide')" + recipeHint + ".";
            }
            if (lower == "outlook.application")
            {
                return "Outlook active: use cu_script(mode:'com_eval', prog_id:'Outlook.Application', script:'...')" + recipeHint + ".";
            }
            if (lower == "acroexch.app")
            {
                return "Acrobat active: use cu_script(mode:'com_eval', prog_id:'AcroExch.App', script:'...')" + recipeHint + ".";
            }
            return singleNonShell + " active: inspect via cu_script(mode:'com_inspect', prog_id:'" + singleNonShell + "') or run via mode:'com_eval'" + recipeHint + ".";
        }

        private static void EnumerateRotDocuments(List<string> target, int maxEntries)
        {
            IRunningObjectTable rot = null;
            IBindCtx bindCtx = null;
            IEnumMoniker enumMoniker = null;
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            try
            {
                if (GetRunningObjectTable(0, out rot) != 0 || rot == null)
                {
                    return;
                }
                if (CreateBindCtx(0, out bindCtx) != 0 || bindCtx == null)
                {
                    return;
                }

                rot.EnumRunning(out enumMoniker);
                if (enumMoniker == null)
                {
                    return;
                }

                IMoniker[] monikers = new IMoniker[1];
                while (target.Count < maxEntries)
                {
                    monikers[0] = null;
                    int hr = enumMoniker.Next(1, monikers, IntPtr.Zero);
                    if (hr != 0 || monikers[0] == null)
                    {
                        break;
                    }

                    try
                    {
                        string displayName = null;
                        try
                        {
                            monikers[0].GetDisplayName(bindCtx, null, out displayName);
                        }
                        catch
                        {
                            displayName = null;
                        }

                        if (!string.IsNullOrEmpty(displayName))
                        {
                            string trimmed = displayName.Trim();
                            if (trimmed.Length > 0 && !IsOpaqueClsidMoniker(trimmed))
                            {
                                if (seen.Add(trimmed))
                                {
                                    target.Add(trimmed);
                                }
                            }
                        }
                    }
                    finally
                    {
                        SafeReleaseCom(monikers[0]);
                        monikers[0] = null;
                    }
                }
            }
            catch
            {
            }
            finally
            {
                SafeReleaseCom(enumMoniker);
                SafeReleaseCom(bindCtx);
                SafeReleaseCom(rot);
            }
        }

        private static bool IsOpaqueClsidMoniker(string name)
        {
            if (name.StartsWith("!{", StringComparison.Ordinal))
            {
                return true;
            }
            if (name.StartsWith("{", StringComparison.Ordinal) && name.EndsWith("}", StringComparison.Ordinal))
            {
                return true;
            }
            return false;
        }

        private static List<string> DetectActiveDeepLinkApps()
        {
            List<string> found = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            Process[] procs = null;
            try
            {
                procs = Process.GetProcesses();
                for (int i = 0; i < procs.Length; i++)
                {
                    Process proc = procs[i];
                    if (proc == null) continue;
                    try
                    {
                        string pname = proc.ProcessName;
                        if (string.IsNullOrEmpty(pname)) continue;

                        if (string.Equals(pname, "WhatsApp", StringComparison.OrdinalIgnoreCase))
                        {
                            if (seen.Add("WhatsApp")) found.Add("WhatsApp");
                        }
                        else if (string.Equals(pname, "WhatsApp.Root", StringComparison.OrdinalIgnoreCase))
                        {
                            if (seen.Add("WhatsApp.Root")) found.Add("WhatsApp.Root");
                        }
                        else if (string.Equals(pname, "Telegram", StringComparison.OrdinalIgnoreCase))
                        {
                            if (seen.Add("Telegram")) found.Add("Telegram");
                        }
                    }
                    catch
                    {
                    }
                    finally
                    {
                        try { proc.Dispose(); } catch { }
                    }
                }
            }
            catch
            {
            }
            return found;
        }

        private static List<string> BuildSuggestedRecipes(
            List<string> activeServers,
            List<string> deeplinkApps,
            List<string> availableRecipes)
        {
            List<string> suggested = new List<string>();
            Dictionary<string, string> availableLookup = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < availableRecipes.Count; i++)
            {
                if (!availableLookup.ContainsKey(availableRecipes[i]))
                {
                    availableLookup[availableRecipes[i]] = availableRecipes[i];
                }
            }

            HashSet<string> added = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            bool hasNonShellActiveMatch = false;

            Dictionary<string, string[]> serverMap = new Dictionary<string, string[]>(StringComparer.OrdinalIgnoreCase);
            serverMap["Excel.Application"] = new string[] { "excel_live" };
            serverMap["Word.Application"] = new string[] { "word_live" };
            serverMap["PowerPoint.Application"] = new string[] { "powerpoint_live" };
            serverMap["Photoshop.Application"] = new string[] { "photoshop" };
            serverMap["Illustrator.Application"] = new string[] { "illustrator" };
            serverMap["Outlook.Application"] = new string[] { "outlook_live", "outlook_classic" };
            serverMap["AcroExch.App"] = new string[] { "acrobat_live", "acrobat_pdf" };
            serverMap["Shell.Application"] = new string[] { "shell_explorer", "explorer_shell" };

            for (int i = 0; i < activeServers.Count; i++)
            {
                string srv = activeServers[i];
                string[] recipeKeys;
                if (serverMap.TryGetValue(srv, out recipeKeys))
                {
                    if (!string.Equals(srv, "Shell.Application", StringComparison.OrdinalIgnoreCase))
                    {
                        hasNonShellActiveMatch = true;
                    }
                    for (int rk = 0; rk < recipeKeys.Length; rk++)
                    {
                        string actualName;
                        if (availableLookup.TryGetValue(recipeKeys[rk], out actualName))
                        {
                            if (added.Add(actualName))
                            {
                                suggested.Add(actualName);
                            }
                            break;
                        }
                    }
                }
            }

            if (deeplinkApps.Count > 0)
            {
                hasNonShellActiveMatch = true;
                for (int dIdx = 0; dIdx < deeplinkApps.Count; dIdx++)
                {
                    string dlApp = (deeplinkApps[dIdx] ?? "").Trim().ToLowerInvariant();
                    string actualName;
                    if (!string.IsNullOrEmpty(dlApp) &&
                        availableLookup.TryGetValue(dlApp, out actualName) &&
                        added.Add(actualName))
                    {
                        suggested.Add(actualName);
                    }
                }
                string fallbackBundle;
                if (availableLookup.TryGetValue("whatsapp_telegram", out fallbackBundle) && added.Add(fallbackBundle))
                {
                    suggested.Add(fallbackBundle);
                }
            }

            if (!hasNonShellActiveMatch || suggested.Count == 0)
            {
                string genericName;
                if (availableLookup.TryGetValue("generic_com_erp", out genericName) && added.Add(genericName))
                {
                    suggested.Add(genericName);
                }
            }

            return suggested;
        }

        private static string TryResolveLocalServerExeFromRegistry(string progId)
        {
            if (string.IsNullOrWhiteSpace(progId)) return null;
            try
            {
                string cleanProgId = progId.Trim();
                string clsid = null;
                using (Microsoft.Win32.RegistryKey clsidKey = Microsoft.Win32.Registry.ClassesRoot.OpenSubKey(cleanProgId + "\\CLSID", false))
                {
                    if (clsidKey != null)
                    {
                        object clsidVal = clsidKey.GetValue("");
                        if (clsidVal != null)
                        {
                            clsid = clsidVal.ToString().Trim();
                        }
                    }
                }
                if (string.IsNullOrEmpty(clsid)) return null;

                string rawServer = null;
                using (Microsoft.Win32.RegistryKey lsKey = Microsoft.Win32.Registry.ClassesRoot.OpenSubKey("CLSID\\" + clsid + "\\LocalServer32", false))
                {
                    if (lsKey != null)
                    {
                        object lsVal = lsKey.GetValue("");
                        if (lsVal != null)
                        {
                            rawServer = lsVal.ToString().Trim();
                        }
                    }
                }
                if (string.IsNullOrEmpty(rawServer)) return null;

                rawServer = Environment.ExpandEnvironmentVariables(rawServer).Trim();
                string exePath = "";
                if (rawServer.StartsWith("\"", StringComparison.Ordinal))
                {
                    int endQuote = rawServer.IndexOf('"', 1);
                    exePath = endQuote > 1 ? rawServer.Substring(1, endQuote - 1).Trim() : rawServer.Trim('"');
                }
                else
                {
                    int exeIdx = rawServer.IndexOf(".exe", StringComparison.OrdinalIgnoreCase);
                    if (exeIdx > 0)
                    {
                        exePath = rawServer.Substring(0, exeIdx + 4).Trim();
                    }
                    else
                    {
                        int spIdx = rawServer.IndexOf(' ');
                        exePath = spIdx > 0 ? rawServer.Substring(0, spIdx).Trim() : rawServer;
                    }
                }
                if (!string.IsNullOrEmpty(exePath))
                {
                    string fileName = Path.GetFileName(exePath);
                    if (!string.IsNullOrEmpty(fileName))
                    {
                        return fileName;
                    }
                }
            }
            catch
            {
            }
            return null;
        }

        internal static string ResolveLaunchExeHintForProgId(string progId)
        {
            string regExe = TryResolveLocalServerExeFromRegistry(progId);
            if (!string.IsNullOrEmpty(regExe))
            {
                return regExe;
            }
            string lower = (progId ?? "").Trim().ToLowerInvariant();
            if (lower == "photoshop.application" || lower == "photoshop") return "Photoshop.exe";
            if (lower == "illustrator.application" || lower == "illustrator") return "Illustrator.exe";
            if (lower == "indesign.application" || lower == "indesign") return "InDesign.exe";
            if (lower == "excel.application" || lower == "excel") return "EXCEL.EXE";
            if (lower == "word.application" || lower == "word") return "WINWORD.EXE";
            if (lower == "powerpoint.application" || lower == "powerpoint") return "POWERPNT.EXE";
            if (lower == "outlook.application" || lower == "outlook") return "OUTLOOK.EXE";
            if (lower == "acroexch.app" || lower == "acrobat") return "Acrobat.exe";
            int dotIdx = (progId ?? "").IndexOf('.');
            string baseName = dotIdx > 0 ? progId.Substring(0, dotIdx).Trim() : (progId ?? "").Trim();
            if (baseName.Length == 0) return "<App>.exe";
            return baseName.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ? baseName : (baseName + ".exe");
        }

        // ====================================================================
        // B. mode: "office_live" (4 Mani su Office Gia Aperto - Zero Focus Steal)
        // ====================================================================
        private Dictionary<string, object> HandleOfficeLive(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            if (IsPanicStopRequested())
            {
                sw.Stop();
                return BuildPanicAbortedResponse("office_live", sw.ElapsedMilliseconds);
            }
            string app = GetString(p, "app", "").Trim().ToLowerInvariant();
            string op = GetString(p, "op", "").Trim().ToLowerInvariant();
            int timeoutMs = ClampInt(GetInt(p, "timeout_ms", 10000), 1000, 30000);

            string progId;
            if (app == "excel")
            {
                progId = "Excel.Application";
            }
            else if (app == "word")
            {
                progId = "Word.Application";
            }
            else if (app == "powerpoint")
            {
                progId = "PowerPoint.Application";
            }
            else
            {
                return BuildError(
                    "office_live",
                    "INVALID_OFFICE_APP",
                    "Unsupported office_live app: '" + app + "'.",
                    "Specifica app: 'excel' | 'word' | 'powerpoint'.");
            }

            if (op.Length == 0)
            {
                return BuildError(
                    "office_live",
                    "INVALID_OFFICE_OP",
                    "Missing required parameter 'op' for office_live.",
                    "Specifica 'op' (es. excel: info/read_range/write_cell/write_range; word: info/read_text/insert_at_selection/append_paragraph/replace_text/set_bookmark; powerpoint: info/read_slide).");
            }

            bool isColdStart;
            bool guardRegistered;
            BeginComOperationGuard(progId, timeoutMs, out isColdStart, out guardRegistered);
            bool opSucceeded = false;

            Dictionary<string, object> result = null;
            Exception staEx;
            bool aborted;
            bool completed;
            try
            {
                completed = RunInStaWithTimeout(delegate()
                {
                    object officeApp = null;
                    try
                    {
                        try
                        {
                            officeApp = Marshal.GetActiveObject(progId);
                        }
                        catch
                        {
                            officeApp = null;
                        }

                        if (officeApp == null)
                        {
                            string launchExe = ResolveLaunchExeHintForProgId(progId);
                            result = BuildError(
                                "office_live",
                                "COM_APP_NOT_RUNNING",
                                progId + " is not currently running.",
                                app + " non e aperto: per file chiusi usa Python o sidecar :3016; se serve aprirlo usa cu_run(action:\"launch_app\", command:\"" + launchExe + "\", reuse_existing:true, snapshot_after:false) e verifica con cu_script(mode:\"com_discover\") prima di riprovare.");
                            result["app"] = app;
                            result["op"] = op;
                            return;
                        }

                        if (app == "excel")
                        {
                            result = ExecuteExcelOp(officeApp, op, p);
                        }
                        else if (app == "word")
                        {
                            result = ExecuteWordOp(officeApp, op, p);
                        }
                        else
                        {
                            result = ExecutePowerPointOp(officeApp, op, p);
                        }
                    }
                    finally
                    {
                        SafeReleaseCom(officeApp);
                    }
                }, timeoutMs, out staEx, out aborted);

                opSucceeded = completed && !aborted && staEx == null && result != null &&
                              result.ContainsKey("ok") && result["ok"] is bool && (bool)result["ok"];
            }
            finally
            {
                EndComOperationGuard(isColdStart, guardRegistered, opSucceeded);
            }

            sw.Stop();

            if (aborted || IsPanicStopRequested())
            {
                Dictionary<string, object> abRes = BuildPanicAbortedResponse("office_live", sw.ElapsedMilliseconds);
                abRes["app"] = app;
                abRes["op"] = op;
                return abRes;
            }

            if (!completed)
            {
                Dictionary<string, object> timeoutRes = BuildError(
                    "office_live",
                    "COM_TIMEOUT",
                    "Office COM operation timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.",
                    "Verifica che " + app + " non sia bloccato da una cella in modifica o da una dialog modale.");
                timeoutRes["app"] = app;
                timeoutRes["op"] = op;
                timeoutRes["duration_ms"] = sw.ElapsedMilliseconds;
                return timeoutRes;
            }

            if (staEx != null)
            {
                Exception root = UnwrapException(staEx);
                Dictionary<string, object> errRes = BuildError(
                    "office_live",
                    "COM_OP_FAILED",
                    "Office COM operation failed: " + root.Message,
                    "Verifica i parametri dell'operazione (sheet/range/cell/bookmark/slide_index) e che il documento non sia in stato modale.");
                errRes["app"] = app;
                errRes["op"] = op;
                errRes["duration_ms"] = sw.ElapsedMilliseconds;
                return errRes;
            }

            if (result == null)
            {
                result = BuildError("office_live", "COM_OP_FAILED", "Office COM operation returned no result.", "Riprova l'operazione.");
                result["app"] = app;
                result["op"] = op;
            }
            result["duration_ms"] = sw.ElapsedMilliseconds;
            return result;
        }

        // ---- Excel Operations ----
        private static Dictionary<string, object> ExecuteExcelOp(object excelApp, string op, Dictionary<string, object> p)
        {
            object workbooks = null;
            object activeWorkbook = null;
            try
            {
                workbooks = ComGet(excelApp, "Workbooks");
                int wbCount = workbooks != null ? Convert.ToInt32(ComGet(workbooks, "Count"), CultureInfo.InvariantCulture) : 0;
                if (wbCount <= 0)
                {
                    Dictionary<string, object> noWb = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active workbook open in Excel.",
                        "Apri una cartella di lavoro in Excel prima di eseguire office_live.");
                    noWb["app"] = "excel";
                    noWb["op"] = op;
                    return noWb;
                }

                activeWorkbook = ComGet(excelApp, "ActiveWorkbook");
                if (activeWorkbook == null)
                {
                    Dictionary<string, object> noWb = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active workbook in Excel.",
                        "Seleziona o apri una cartella di lavoro in Excel.");
                    noWb["app"] = "excel";
                    noWb["op"] = op;
                    return noWb;
                }

                switch (op)
                {
                    case "info":
                        return ExecuteExcelInfo(excelApp, activeWorkbook);
                    case "read_range":
                        return ExecuteExcelReadRange(excelApp, activeWorkbook, p);
                    case "write_cell":
                        return ExecuteExcelWriteCell(excelApp, activeWorkbook, p);
                    case "write_range":
                        return ExecuteExcelWriteRange(excelApp, activeWorkbook, p);
                    default:
                    {
                        Dictionary<string, object> inv = BuildError(
                            "office_live",
                            "INVALID_OFFICE_OP",
                            "Unsupported Excel op: '" + op + "'.",
                            "Operazioni Excel supportate: 'info', 'read_range', 'write_cell', 'write_range'.");
                        inv["app"] = "excel";
                        inv["op"] = op;
                        return inv;
                    }
                }
            }
            finally
            {
                SafeReleaseCom(activeWorkbook);
                SafeReleaseCom(workbooks);
            }
        }

        private static object ResolveExcelWorksheet(object excelApp, object workbook, string sheetName)
        {
            if (string.IsNullOrEmpty(sheetName))
            {
                return ComGet(excelApp, "ActiveSheet");
            }

            object worksheets = null;
            try
            {
                worksheets = ComGet(workbook, "Worksheets");
                return ComGetOrCall(worksheets, "Item", sheetName);
            }
            finally
            {
                SafeReleaseCom(worksheets);
            }
        }

        private static Dictionary<string, object> ExecuteExcelInfo(object excelApp, object activeWorkbook)
        {
            object activeSheet = null;
            object worksheets = null;
            object usedRange = null;
            object selection = null;
            try
            {
                string wbName = SafeComString(activeWorkbook, "Name");
                string wbFullName = SafeComString(activeWorkbook, "FullName");

                activeSheet = ComGet(excelApp, "ActiveSheet");
                string activeSheetName = activeSheet != null ? SafeComString(activeSheet, "Name") : "";

                List<string> sheetNames = new List<string>();
                worksheets = ComGet(activeWorkbook, "Worksheets");
                if (worksheets != null)
                {
                    int wsCount = Convert.ToInt32(ComGet(worksheets, "Count"), CultureInfo.InvariantCulture);
                    int cap = Math.Min(wsCount, 100);
                    for (int i = 1; i <= cap; i++)
                    {
                        object ws = null;
                        try
                        {
                            ws = ComGetOrCall(worksheets, "Item", i);
                            if (ws != null)
                            {
                                sheetNames.Add(SafeComString(ws, "Name"));
                            }
                        }
                        finally
                        {
                            SafeReleaseCom(ws);
                        }
                    }
                }

                string usedRangeAddress = "";
                if (activeSheet != null)
                {
                    try
                    {
                        usedRange = ComGet(activeSheet, "UsedRange");
                        if (usedRange != null)
                        {
                            usedRangeAddress = SafeComString(usedRange, "Address");
                        }
                    }
                    catch
                    {
                        usedRangeAddress = "";
                    }
                }

                string selectionAddress = "";
                try
                {
                    selection = ComGet(excelApp, "Selection");
                    if (selection != null)
                    {
                        selectionAddress = SafeComString(selection, "Address");
                    }
                }
                catch
                {
                    selectionAddress = "";
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "excel";
                res["op"] = "info";
                res["workbook_name"] = wbName;
                res["workbook_full_name"] = wbFullName;
                res["active_sheet"] = activeSheetName;
                res["sheets"] = sheetNames;
                res["used_range_address"] = usedRangeAddress;
                res["selection_address"] = selectionAddress;
                return res;
            }
            finally
            {
                SafeReleaseCom(selection);
                SafeReleaseCom(usedRange);
                SafeReleaseCom(worksheets);
                SafeReleaseCom(activeSheet);
            }
        }

        private static Dictionary<string, object> ExecuteExcelReadRange(object excelApp, object activeWorkbook, Dictionary<string, object> p)
        {
            string sheetParam = GetString(p, "sheet", "").Trim();
            string rangeParam = GetString(p, "range", "").Trim();

            object sheet = null;
            object baseRange = null;
            object readRange = null;
            object rowsObj = null;
            object colsObj = null;
            try
            {
                try
                {
                    sheet = ResolveExcelWorksheet(excelApp, activeWorkbook, sheetParam);
                }
                catch
                {
                    Dictionary<string, object> notFound = BuildError(
                        "office_live",
                        "SHEET_NOT_FOUND",
                        "Worksheet '" + sheetParam + "' not found.",
                        "Chiama office_live con app:'excel', op:'info' per leggere i nomi esatti dei fogli.");
                    notFound["app"] = "excel";
                    notFound["op"] = "read_range";
                    return notFound;
                }

                string actualSheetName = SafeComString(sheet, "Name");
                if (rangeParam.Length > 0)
                {
                    baseRange = ComGetOrCall(sheet, "Range", rangeParam);
                }
                else
                {
                    baseRange = ComGet(sheet, "UsedRange");
                }

                rowsObj = ComGet(baseRange, "Rows");
                colsObj = ComGet(baseRange, "Columns");
                int totalRows = Convert.ToInt32(ComGet(rowsObj, "Count"), CultureInfo.InvariantCulture);
                int totalCols = Convert.ToInt32(ComGet(colsObj, "Count"), CultureInfo.InvariantCulture);

                const int MaxCells = 500;
                bool truncated = false;
                int targetRows = totalRows;
                int targetCols = totalCols;

                if (totalRows > 0 && totalCols > 0 && ((long)totalRows * (long)totalCols) > MaxCells)
                {
                    truncated = true;
                    if (totalCols > MaxCells)
                    {
                        targetCols = MaxCells;
                        targetRows = 1;
                    }
                    else
                    {
                        targetCols = totalCols;
                        targetRows = Math.Max(1, MaxCells / targetCols);
                    }
                    readRange = ComGetOrCall(baseRange, "Resize", targetRows, targetCols);
                }
                else
                {
                    readRange = baseRange;
                }

                string resolvedAddress = SafeComString(readRange, "Address");
                object rawVal = ComGet(readRange, "Value2");

                List<object> values = new List<object>();
                int outRows = 0;
                int outCols = 0;

                Array arr = rawVal as Array;
                if (arr != null && arr.Rank == 2)
                {
                    int rLow = arr.GetLowerBound(0);
                    int rHigh = arr.GetUpperBound(0);
                    int cLow = arr.GetLowerBound(1);
                    int cHigh = arr.GetUpperBound(1);
                    outRows = (rHigh - rLow) + 1;
                    outCols = (cHigh - cLow) + 1;

                    for (int r = rLow; r <= rHigh; r++)
                    {
                        List<object> rowList = new List<object>(outCols);
                        for (int c = cLow; c <= cHigh; c++)
                        {
                            rowList.Add(NormalizeCellValue(arr.GetValue(r, c)));
                        }
                        values.Add(rowList);
                    }
                }
                else
                {
                    outRows = 1;
                    outCols = 1;
                    List<object> singleRow = new List<object>(1);
                    singleRow.Add(NormalizeCellValue(rawVal));
                    values.Add(singleRow);
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "excel";
                res["op"] = "read_range";
                res["sheet"] = actualSheetName;
                res["range"] = resolvedAddress;
                res["values"] = values;
                res["rows_count"] = outRows;
                res["cols_count"] = outCols;
                res["truncated"] = truncated;
                return res;
            }
            finally
            {
                if (readRange != null && !object.ReferenceEquals(readRange, baseRange))
                {
                    SafeReleaseCom(readRange);
                }
                SafeReleaseCom(colsObj);
                SafeReleaseCom(rowsObj);
                SafeReleaseCom(baseRange);
                SafeReleaseCom(sheet);
            }
        }

        private static Dictionary<string, object> ExecuteExcelWriteCell(object excelApp, object activeWorkbook, Dictionary<string, object> p)
        {
            string cellAddr = GetString(p, "cell", GetString(p, "range", "")).Trim();
            string sheetParam = GetString(p, "sheet", "").Trim();
            bool save = GetBool(p, "save", false);
            bool hasFormula = p.ContainsKey("formula") && p["formula"] != null && p["formula"].ToString().Length > 0;
            bool hasValue = p.ContainsKey("value");

            if (cellAddr.Length == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'cell' for Excel write_cell.",
                    "Specifica 'cell' (es. 'B4') e 'value' oppure 'formula'.");
                miss["app"] = "excel";
                miss["op"] = "write_cell";
                return miss;
            }
            if (!hasFormula && !hasValue)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'value' or 'formula' for Excel write_cell.",
                    "Specifica almeno 'value' oppure 'formula'.");
                miss["app"] = "excel";
                miss["op"] = "write_cell";
                return miss;
            }

            object sheet = null;
            object cellRange = null;
            try
            {
                try
                {
                    sheet = ResolveExcelWorksheet(excelApp, activeWorkbook, sheetParam);
                }
                catch
                {
                    Dictionary<string, object> notFound = BuildError(
                        "office_live",
                        "SHEET_NOT_FOUND",
                        "Worksheet '" + sheetParam + "' not found.",
                        "Chiama office_live con app:'excel', op:'info' per leggere i nomi esatti dei fogli.");
                    notFound["app"] = "excel";
                    notFound["op"] = "write_cell";
                    return notFound;
                }

                string actualSheetName = SafeComString(sheet, "Name");
                cellRange = ComGetOrCall(sheet, "Range", cellAddr);

                if (hasFormula)
                {
                    ComSet(cellRange, "Formula", p["formula"].ToString());
                }
                else
                {
                    object val = PrepareExcelCellInput(p["value"]);
                    ComSet(cellRange, "Value2", val);
                }

                if (save)
                {
                    ComCall(activeWorkbook, "Save");
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "excel";
                res["op"] = "write_cell";
                res["sheet"] = actualSheetName;
                res["cell"] = SafeComString(cellRange, "Address");
                res["saved"] = save;
                return res;
            }
            finally
            {
                SafeReleaseCom(cellRange);
                SafeReleaseCom(sheet);
            }
        }

        private static Dictionary<string, object> ExecuteExcelWriteRange(object excelApp, object activeWorkbook, Dictionary<string, object> p)
        {
            string rangeAddr = GetString(p, "range", "").Trim();
            string sheetParam = GetString(p, "sheet", "").Trim();
            bool save = GetBool(p, "save", false);

            if (rangeAddr.Length == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'range' for Excel write_range.",
                    "Specifica 'range' (es. 'A1:C2') e 'values' (array 2D).");
                miss["app"] = "excel";
                miss["op"] = "write_range";
                return miss;
            }

            ArrayList outerRows = p.ContainsKey("values") ? AsArrayList(p["values"]) : null;
            if (outerRows == null || outerRows.Count == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing or empty 2D array 'values' for Excel write_range.",
                    "Specifica 'values' come array 2D non vuoto (es. [[\"A\", 1], [\"B\", 2]]).");
                miss["app"] = "excel";
                miss["op"] = "write_range";
                return miss;
            }

            int rowCount = outerRows.Count;
            int colCount = 0;
            List<ArrayList> parsedRows = new List<ArrayList>(rowCount);
            for (int r = 0; r < rowCount; r++)
            {
                ArrayList rowList = AsArrayList(outerRows[r]);
                if (rowList == null)
                {
                    rowList = new ArrayList();
                    rowList.Add(outerRows[r]);
                }
                if (rowList.Count > colCount)
                {
                    colCount = rowList.Count;
                }
                parsedRows.Add(rowList);
            }

            if (colCount <= 0)
            {
                Dictionary<string, object> inv = BuildError(
                    "office_live",
                    "INVALID_PARAM",
                    "2D array 'values' contains zero columns.",
                    "Fornisci almeno una colonna per riga in 'values'.");
                inv["app"] = "excel";
                inv["op"] = "write_range";
                return inv;
            }

            object[,] matrix = new object[rowCount, colCount];
            for (int r = 0; r < rowCount; r++)
            {
                ArrayList rowList = parsedRows[r];
                for (int c = 0; c < colCount; c++)
                {
                    matrix[r, c] = (c < rowList.Count) ? PrepareExcelCellInput(rowList[c]) : "";
                }
            }

            object sheet = null;
            object baseRange = null;
            object writeRange = null;
            object rowsObj = null;
            object colsObj = null;
            try
            {
                try
                {
                    sheet = ResolveExcelWorksheet(excelApp, activeWorkbook, sheetParam);
                }
                catch
                {
                    Dictionary<string, object> notFound = BuildError(
                        "office_live",
                        "SHEET_NOT_FOUND",
                        "Worksheet '" + sheetParam + "' not found.",
                        "Chiama office_live con app:'excel', op:'info' per leggere i nomi esatti dei fogli.");
                    notFound["app"] = "excel";
                    notFound["op"] = "write_range";
                    return notFound;
                }

                string actualSheetName = SafeComString(sheet, "Name");
                baseRange = ComGetOrCall(sheet, "Range", rangeAddr);
                rowsObj = ComGet(baseRange, "Rows");
                colsObj = ComGet(baseRange, "Columns");
                int curRows = Convert.ToInt32(ComGet(rowsObj, "Count"), CultureInfo.InvariantCulture);
                int curCols = Convert.ToInt32(ComGet(colsObj, "Count"), CultureInfo.InvariantCulture);

                if (curRows != rowCount || curCols != colCount)
                {
                    writeRange = ComGetOrCall(baseRange, "Resize", rowCount, colCount);
                }
                else
                {
                    writeRange = baseRange;
                }

                ComSet(writeRange, "Value2", matrix);

                if (save)
                {
                    ComCall(activeWorkbook, "Save");
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "excel";
                res["op"] = "write_range";
                res["sheet"] = actualSheetName;
                res["range"] = SafeComString(writeRange, "Address");
                res["rows_written"] = rowCount;
                res["cols_written"] = colCount;
                res["saved"] = save;
                return res;
            }
            finally
            {
                if (writeRange != null && !object.ReferenceEquals(writeRange, baseRange))
                {
                    SafeReleaseCom(writeRange);
                }
                SafeReleaseCom(colsObj);
                SafeReleaseCom(rowsObj);
                SafeReleaseCom(baseRange);
                SafeReleaseCom(sheet);
            }
        }

        // ---- Word Operations ----
        private static Dictionary<string, object> ExecuteWordOp(object wordApp, string op, Dictionary<string, object> p)
        {
            object documents = null;
            object activeDoc = null;
            try
            {
                documents = ComGet(wordApp, "Documents");
                int docCount = documents != null ? Convert.ToInt32(ComGet(documents, "Count"), CultureInfo.InvariantCulture) : 0;
                if (docCount <= 0)
                {
                    Dictionary<string, object> noDoc = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active document open in Word.",
                        "Apri un documento in Word prima di eseguire office_live.");
                    noDoc["app"] = "word";
                    noDoc["op"] = op;
                    return noDoc;
                }

                activeDoc = ComGet(wordApp, "ActiveDocument");
                if (activeDoc == null)
                {
                    Dictionary<string, object> noDoc = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active document in Word.",
                        "Seleziona o apri un documento in Word.");
                    noDoc["app"] = "word";
                    noDoc["op"] = op;
                    return noDoc;
                }

                switch (op)
                {
                    case "info":
                        return ExecuteWordInfo(wordApp, activeDoc);
                    case "read_text":
                        return ExecuteWordReadText(activeDoc, p);
                    case "insert_at_selection":
                        return ExecuteWordInsertAtSelection(wordApp, p);
                    case "append_paragraph":
                        return ExecuteWordAppendParagraph(activeDoc, p);
                    case "replace_text":
                        return ExecuteWordReplaceText(activeDoc, p);
                    case "set_bookmark":
                        return ExecuteWordSetBookmark(activeDoc, p);
                    default:
                    {
                        Dictionary<string, object> inv = BuildError(
                            "office_live",
                            "INVALID_OFFICE_OP",
                            "Unsupported Word op: '" + op + "'.",
                            "Operazioni Word supportate: 'info', 'read_text', 'insert_at_selection', 'append_paragraph', 'replace_text', 'set_bookmark'.");
                        inv["app"] = "word";
                        inv["op"] = op;
                        return inv;
                    }
                }
            }
            finally
            {
                SafeReleaseCom(activeDoc);
                SafeReleaseCom(documents);
            }
        }

        private static Dictionary<string, object> ExecuteWordInfo(object wordApp, object activeDoc)
        {
            object paragraphs = null;
            object bookmarks = null;
            object selection = null;
            try
            {
                string docName = SafeComString(activeDoc, "Name");
                string docFullName = SafeComString(activeDoc, "FullName");

                int paraCount = 0;
                paragraphs = ComGet(activeDoc, "Paragraphs");
                if (paragraphs != null)
                {
                    paraCount = Convert.ToInt32(ComGet(paragraphs, "Count"), CultureInfo.InvariantCulture);
                }

                List<string> bookmarkNames = new List<string>();
                bookmarks = ComGet(activeDoc, "Bookmarks");
                if (bookmarks != null)
                {
                    int bmCount = Convert.ToInt32(ComGet(bookmarks, "Count"), CultureInfo.InvariantCulture);
                    int cap = Math.Min(bmCount, 40);
                    for (int i = 1; i <= cap; i++)
                    {
                        object bm = null;
                        try
                        {
                            bm = ComGetOrCall(bookmarks, "Item", i);
                            if (bm != null)
                            {
                                bookmarkNames.Add(SafeComString(bm, "Name"));
                            }
                        }
                        finally
                        {
                            SafeReleaseCom(bm);
                        }
                    }
                }

                string selectionText = "";
                try
                {
                    selection = ComGet(wordApp, "Selection");
                    if (selection != null)
                    {
                        selectionText = SafeComString(selection, "Text").Replace("\r", "\n");
                        if (selectionText.Length > 500)
                        {
                            selectionText = selectionText.Substring(0, 500);
                        }
                    }
                }
                catch
                {
                    selectionText = "";
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "info";
                res["document_name"] = docName;
                res["document_full_name"] = docFullName;
                res["paragraphs_count"] = paraCount;
                res["bookmarks"] = bookmarkNames;
                res["selection_text"] = selectionText;
                return res;
            }
            finally
            {
                SafeReleaseCom(selection);
                SafeReleaseCom(bookmarks);
                SafeReleaseCom(paragraphs);
            }
        }

        private static Dictionary<string, object> ExecuteWordReadText(object activeDoc, Dictionary<string, object> p)
        {
            int maxBytes = ClampInt(GetInt(p, "max_bytes", 12288), 256, 65536);
            int startPara = GetInt(p, "start_para", 1);
            if (startPara < 1) startPara = 1;
            int maxParas = ClampInt(GetInt(p, "max_paras", 80), 1, 1000);

            object paragraphs = null;
            try
            {
                paragraphs = ComGet(activeDoc, "Paragraphs");
                int totalParas = paragraphs != null ? Convert.ToInt32(ComGet(paragraphs, "Count"), CultureInfo.InvariantCulture) : 0;

                StringBuilder sb = new StringBuilder();
                int currentBytes = 0;
                bool truncated = false;
                int parasRead = 0;

                int endPara = Math.Min(totalParas, startPara + maxParas - 1);
                for (int i = startPara; i <= endPara; i++)
                {
                    object para = null;
                    object paraRange = null;
                    try
                    {
                        para = ComGetOrCall(paragraphs, "Item", i);
                        if (para == null) continue;
                        paraRange = ComGet(para, "Range");
                        if (paraRange == null) continue;

                        string raw = SafeComString(paraRange, "Text");
                        string clean = raw.Replace("\r\n", "\n").Replace("\r", "\n");
                        int chunkBytes = Encoding.UTF8.GetByteCount(clean);

                        if (currentBytes + chunkBytes > maxBytes)
                        {
                            int remaining = maxBytes - currentBytes;
                            if (remaining > 0)
                            {
                                bool cutDummy;
                                sb.Append(TruncateUtf8(clean, remaining, out cutDummy));
                            }
                            truncated = true;
                            break;
                        }

                        sb.Append(clean);
                        currentBytes += chunkBytes;
                        parasRead++;
                    }
                    finally
                    {
                        SafeReleaseCom(paraRange);
                        SafeReleaseCom(para);
                    }
                }

                if (endPara < totalParas)
                {
                    truncated = true;
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "read_text";
                res["text"] = sb.ToString();
                res["total_paragraphs"] = totalParas;
                res["start_para"] = startPara;
                res["paragraphs_read"] = parasRead;
                res["truncated"] = truncated;
                return res;
            }
            finally
            {
                SafeReleaseCom(paragraphs);
            }
        }

        private static Dictionary<string, object> ExecuteWordInsertAtSelection(object wordApp, Dictionary<string, object> p)
        {
            if (!p.ContainsKey("text") || p["text"] == null)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'text' for Word insert_at_selection.",
                    "Specifica 'text' da inserire alla posizione corrente del cursore.");
                miss["app"] = "word";
                miss["op"] = "insert_at_selection";
                return miss;
            }

            string text = p["text"].ToString();
            object selection = null;
            try
            {
                selection = ComGet(wordApp, "Selection");
                ComCall(selection, "TypeText", text);

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "insert_at_selection";
                res["chars_inserted"] = text.Length;
                return res;
            }
            finally
            {
                SafeReleaseCom(selection);
            }
        }

        private static Dictionary<string, object> ExecuteWordAppendParagraph(object activeDoc, Dictionary<string, object> p)
        {
            if (!p.ContainsKey("text") || p["text"] == null)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'text' for Word append_paragraph.",
                    "Specifica 'text' da accodare come nuovo paragrafo.");
                miss["app"] = "word";
                miss["op"] = "append_paragraph";
                return miss;
            }

            string text = p["text"].ToString();
            object content = null;
            try
            {
                content = ComGet(activeDoc, "Content");
                ComCall(content, "InsertParagraphAfter");
                ComCall(content, "InsertAfter", text);

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "append_paragraph";
                res["chars_appended"] = text.Length;
                return res;
            }
            finally
            {
                SafeReleaseCom(content);
            }
        }

        private static Dictionary<string, object> ExecuteWordReplaceText(object activeDoc, Dictionary<string, object> p)
        {
            string findText = GetString(p, "find", "");
            string replaceText = GetString(p, "replace", "");
            bool replaceAll = GetBool(p, "replace_all", false);

            if (findText.Length == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'find' for Word replace_text.",
                    "Specifica 'find' (testo da cercare) e 'replace' (testo sostitutivo).");
                miss["app"] = "word";
                miss["op"] = "replace_text";
                return miss;
            }

            object content = null;
            object findObj = null;
            object replacementObj = null;
            try
            {
                content = ComGet(activeDoc, "Content");
                findObj = ComGet(content, "Find");
                ComCall(findObj, "ClearFormatting");
                replacementObj = ComGet(findObj, "Replacement");
                if (replacementObj != null)
                {
                    ComCall(replacementObj, "ClearFormatting");
                }

                // Word Find.Execute(FindText, MatchCase, MatchWholeWord, MatchWildcards,
                //   MatchSoundsLike, MatchAllWordForms, Forward, Wrap, Format,
                //   ReplaceWith, Replace, MatchKashida, MatchDiacritics, MatchAlefHamza, MatchControl)
                int wdFindContinue = 1;
                int wdReplace = replaceAll ? 2 : 1; // wdReplaceAll=2, wdReplaceOne=1
                object execRes = ComCall(
                    findObj,
                    "Execute",
                    findText,
                    false,
                    false,
                    false,
                    false,
                    false,
                    true,
                    wdFindContinue,
                    false,
                    replaceText,
                    wdReplace,
                    Missing.Value,
                    Missing.Value,
                    Missing.Value,
                    Missing.Value);

                bool replaced = execRes != null && Convert.ToBoolean(execRes, CultureInfo.InvariantCulture);

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "replace_text";
                res["find"] = findText;
                res["replace"] = replaceText;
                res["replace_all"] = replaceAll;
                res["replaced"] = replaced;
                return res;
            }
            finally
            {
                SafeReleaseCom(replacementObj);
                SafeReleaseCom(findObj);
                SafeReleaseCom(content);
            }
        }

        private static Dictionary<string, object> ExecuteWordSetBookmark(object activeDoc, Dictionary<string, object> p)
        {
            string bookmarkName = GetString(p, "bookmark", "").Trim();
            string text = GetString(p, "text", "");

            if (bookmarkName.Length == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "office_live",
                    "MISSING_PARAM",
                    "Missing required parameter 'bookmark' for Word set_bookmark.",
                    "Specifica 'bookmark' e 'text'. Chiama op:'info' per leggere i segnalibri esistenti.");
                miss["app"] = "word";
                miss["op"] = "set_bookmark";
                return miss;
            }

            object bookmarks = null;
            object bm = null;
            object bmRange = null;
            try
            {
                bookmarks = ComGet(activeDoc, "Bookmarks");
                object existsObj = ComGetOrCall(bookmarks, "Exists", bookmarkName);
                bool exists = existsObj != null && Convert.ToBoolean(existsObj, CultureInfo.InvariantCulture);
                if (!exists)
                {
                    Dictionary<string, object> notFound = BuildError(
                        "office_live",
                        "BOOKMARK_NOT_FOUND",
                        "Bookmark '" + bookmarkName + "' not found in active Word document.",
                        "Chiama office_live con app:'word', op:'info' per ottenere l'elenco dei segnalibri disponibili.");
                    notFound["app"] = "word";
                    notFound["op"] = "set_bookmark";
                    notFound["bookmark"] = bookmarkName;
                    return notFound;
                }

                bm = ComGetOrCall(bookmarks, "Item", bookmarkName);
                bmRange = ComGet(bm, "Range");
                ComSet(bmRange, "Text", text);

                // Ripristina il segnalibro sul range aggiornato per consentire riletture/aggiornamenti successivi
                try
                {
                    ComCall(bookmarks, "Add", bookmarkName, bmRange);
                }
                catch
                {
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "word";
                res["op"] = "set_bookmark";
                res["bookmark"] = bookmarkName;
                res["chars_written"] = text.Length;
                return res;
            }
            finally
            {
                SafeReleaseCom(bmRange);
                SafeReleaseCom(bm);
                SafeReleaseCom(bookmarks);
            }
        }

        // ---- PowerPoint Operations ----
        private static Dictionary<string, object> ExecutePowerPointOp(object pptApp, string op, Dictionary<string, object> p)
        {
            object presentations = null;
            object activePres = null;
            try
            {
                presentations = ComGet(pptApp, "Presentations");
                int presCount = presentations != null ? Convert.ToInt32(ComGet(presentations, "Count"), CultureInfo.InvariantCulture) : 0;
                if (presCount <= 0)
                {
                    Dictionary<string, object> noPres = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active presentation open in PowerPoint.",
                        "Apri una presentazione in PowerPoint prima di eseguire office_live.");
                    noPres["app"] = "powerpoint";
                    noPres["op"] = op;
                    return noPres;
                }

                activePres = ComGet(pptApp, "ActivePresentation");
                if (activePres == null)
                {
                    Dictionary<string, object> noPres = BuildError(
                        "office_live",
                        "NO_ACTIVE_DOCUMENT",
                        "No active presentation in PowerPoint.",
                        "Seleziona o apri una presentazione in PowerPoint.");
                    noPres["app"] = "powerpoint";
                    noPres["op"] = op;
                    return noPres;
                }

                switch (op)
                {
                    case "info":
                        return ExecutePowerPointInfo(activePres);
                    case "read_slide":
                        return ExecutePowerPointReadSlide(activePres, p);
                    default:
                    {
                        Dictionary<string, object> inv = BuildError(
                            "office_live",
                            "INVALID_OFFICE_OP",
                            "Unsupported PowerPoint op: '" + op + "'.",
                            "Operazioni PowerPoint supportate: 'info', 'read_slide'.");
                        inv["app"] = "powerpoint";
                        inv["op"] = op;
                        return inv;
                    }
                }
            }
            finally
            {
                SafeReleaseCom(activePres);
                SafeReleaseCom(presentations);
            }
        }

        private static Dictionary<string, object> ExecutePowerPointInfo(object activePres)
        {
            object slides = null;
            try
            {
                string presName = SafeComString(activePres, "Name");
                slides = ComGet(activePres, "Slides");
                int slidesCount = slides != null ? Convert.ToInt32(ComGet(slides, "Count"), CultureInfo.InvariantCulture) : 0;

                List<string> titles = new List<string>();
                int cap = Math.Min(slidesCount, 40);
                for (int i = 1; i <= cap; i++)
                {
                    object slide = null;
                    object shapes = null;
                    object titleShape = null;
                    object tf = null;
                    object tr = null;
                    try
                    {
                        slide = ComGetOrCall(slides, "Item", i);
                        string titleText = "";
                        if (slide != null)
                        {
                            shapes = ComGet(slide, "Shapes");
                            if (shapes != null && IsMsoTrue(ComGet(shapes, "HasTitle")))
                            {
                                titleShape = ComGet(shapes, "Title");
                                if (titleShape != null && IsMsoTrue(ComGet(titleShape, "HasTextFrame")))
                                {
                                    tf = ComGet(titleShape, "TextFrame");
                                    if (tf != null && IsMsoTrue(ComGet(tf, "HasText")))
                                    {
                                        tr = ComGet(tf, "TextRange");
                                        if (tr != null)
                                        {
                                            titleText = SafeComString(tr, "Text").Replace("\r", " ").Replace("\n", " ").Trim();
                                        }
                                    }
                                }
                            }
                        }
                        titles.Add(titleText);
                    }
                    catch
                    {
                        titles.Add("");
                    }
                    finally
                    {
                        SafeReleaseCom(tr);
                        SafeReleaseCom(tf);
                        SafeReleaseCom(titleShape);
                        SafeReleaseCom(shapes);
                        SafeReleaseCom(slide);
                    }
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "powerpoint";
                res["op"] = "info";
                res["presentation_name"] = presName;
                res["slides_count"] = slidesCount;
                res["slide_titles"] = titles;
                return res;
            }
            finally
            {
                SafeReleaseCom(slides);
            }
        }

        private static Dictionary<string, object> ExecutePowerPointReadSlide(object activePres, Dictionary<string, object> p)
        {
            int slideIndex = GetInt(p, "slide_index", 1);
            object slides = null;
            object slide = null;
            object shapes = null;
            try
            {
                slides = ComGet(activePres, "Slides");
                int slidesCount = slides != null ? Convert.ToInt32(ComGet(slides, "Count"), CultureInfo.InvariantCulture) : 0;

                if (slideIndex < 1 || slideIndex > slidesCount)
                {
                    Dictionary<string, object> badIdx = BuildError(
                        "office_live",
                        "INVALID_SLIDE_INDEX",
                        "Slide index " + slideIndex.ToString(CultureInfo.InvariantCulture) + " is out of range (1.." + slidesCount.ToString(CultureInfo.InvariantCulture) + ").",
                        "Specifica un slide_index compreso tra 1 e " + slidesCount.ToString(CultureInfo.InvariantCulture) + ".");
                    badIdx["app"] = "powerpoint";
                    badIdx["op"] = "read_slide";
                    return badIdx;
                }

                slide = ComGetOrCall(slides, "Item", slideIndex);
                shapes = ComGet(slide, "Shapes");
                int shapesCount = shapes != null ? Convert.ToInt32(ComGet(shapes, "Count"), CultureInfo.InvariantCulture) : 0;

                List<string> texts = new List<string>();
                for (int i = 1; i <= shapesCount; i++)
                {
                    object shape = null;
                    object tf = null;
                    object tr = null;
                    try
                    {
                        shape = ComGetOrCall(shapes, "Item", i);
                        if (shape != null && IsMsoTrue(ComGet(shape, "HasTextFrame")))
                        {
                            tf = ComGet(shape, "TextFrame");
                            if (tf != null && IsMsoTrue(ComGet(tf, "HasText")))
                            {
                                tr = ComGet(tf, "TextRange");
                                if (tr != null)
                                {
                                    string t = SafeComString(tr, "Text").Replace("\r\n", "\n").Replace("\r", "\n").Trim();
                                    if (t.Length > 0)
                                    {
                                        texts.Add(t);
                                    }
                                }
                            }
                        }
                    }
                    catch
                    {
                    }
                    finally
                    {
                        SafeReleaseCom(tr);
                        SafeReleaseCom(tf);
                        SafeReleaseCom(shape);
                    }
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["ok"] = true;
                res["mode"] = "office_live";
                res["app"] = "powerpoint";
                res["op"] = "read_slide";
                res["slide_index"] = slideIndex;
                res["slides_count"] = slidesCount;
                res["texts"] = texts;
                res["text"] = string.Join("\n", texts.ToArray());
                return res;
            }
            finally
            {
                SafeReleaseCom(shapes);
                SafeReleaseCom(slide);
                SafeReleaseCom(slides);
            }
        }

        // ====================================================================
        // C. mode: "adobe_jsx" (Photoshop / Illustrator Gia Aperti + 1 Ctrl+Z)
        // ====================================================================
        private const string AdobeExportSeparator = "\n__AI_EXP_SEP__";
        private const string AdobeHistorySeparator = "\n__AI_HIST_WRAPPED__:";
        private const int AdobeJsxMaxResultBytes = 4096;

        private static string BuildAdobeJsxEnvelope(
            string jsxCode,
            bool applyWrap,
            string historyName,
            string inlineExportJpgFullPath)
        {
            string escapedSrc = EscapeJsString(jsxCode);
            StringBuilder sb = new StringBuilder();
            if (applyWrap)
            {
                sb.AppendLine("var __aiHistRes = \"\";");
                sb.AppendLine("var __aiHistWrapped = \"0\";");
            }
            sb.AppendLine("function __aiRunCore() {");
            sb.AppendLine("  var __prevDlg = null;");
            sb.AppendLine("  try { if (typeof DialogModes !== \"undefined\") { __prevDlg = app.displayDialogs; app.displayDialogs = DialogModes.NO; } } catch (__d0) {}");
            sb.AppendLine("  try {");
            sb.AppendLine("    var __src = \"" + escapedSrc + "\";");
            sb.AppendLine("    var __val;");
            sb.AppendLine("    try {");
            sb.AppendLine("      __val = eval(__src);");
            sb.AppendLine("    } catch (__e1) {");
            sb.AppendLine("      if (__e1 && __e1.number === 30) {");
            sb.AppendLine("        __val = (new Function(__src))();");
            sb.AppendLine("      } else {");
            sb.AppendLine("        throw __e1;");
            sb.AppendLine("      }");
            sb.AppendLine("    }");
            sb.AppendLine("    return (typeof __val === \"undefined\" || __val === null) ? \"\" : String(__val);");
            sb.AppendLine("  } catch (__e) {");
            sb.AppendLine("    return \"__AI_JSX_ERR__:\" + (__e && __e.name ? __e.name : \"Error\") + \" (line \" + (__e && __e.line ? __e.line : \"?\") + \"): \" + (__e && __e.message ? __e.message : String(__e));");
            sb.AppendLine("  } finally {");
            sb.AppendLine("    try { if (__prevDlg !== null) app.displayDialogs = __prevDlg; } catch (__d1) {}");
            sb.AppendLine("  }");
            sb.AppendLine("}");
            if (applyWrap)
            {
                string escapedHist = EscapeJsString(historyName);
                sb.AppendLine("try {");
                sb.AppendLine("  if (app.documents.length > 0) {");
                sb.AppendLine("    __aiHistWrapped = \"1\";");
                sb.AppendLine("    app.activeDocument.suspendHistory(\"" + escapedHist + "\", \"__aiHistRes = __aiRunCore();\");");
                sb.AppendLine("  } else {");
                sb.AppendLine("    __aiHistRes = __aiRunCore();");
                sb.AppendLine("  }");
                sb.AppendLine("} catch (__eh) {");
                sb.AppendLine("  __aiHistWrapped = \"0\";");
                sb.AppendLine("  __aiHistRes = \"__AI_JSX_ERR__:\" + (__eh && __eh.name ? __eh.name : \"Error\") + \" (line \" + (__eh && __eh.line ? __eh.line : \"?\") + \"): \" + (__eh && __eh.message ? __eh.message : String(__eh));");
                sb.AppendLine("}");
            }

            string outExpr = applyWrap ? "__aiHistRes" : "__aiRunCore()";
            string histSuffixExpr = applyWrap ? " + \"\\n__AI_HIST_WRAPPED__:\" + __aiHistWrapped" : "";
            if (!string.IsNullOrEmpty(inlineExportJpgFullPath))
            {
                string jsPath = EscapeJsString(inlineExportJpgFullPath.Replace('\\', '/'));
                sb.AppendLine("var __aiOut = " + outExpr + ";");
                sb.AppendLine("var __aiExpTag = \"\";");
                sb.AppendLine("if (String(__aiOut).indexOf(\"__AI_JSX_ERR__:\") !== 0) {");
                sb.AppendLine("  var __prevDlgExp = null;");
                sb.AppendLine("  try { if (typeof DialogModes !== \"undefined\") { __prevDlgExp = app.displayDialogs; app.displayDialogs = DialogModes.NO; } } catch (__de0) {}");
                sb.AppendLine("  try {");
                sb.AppendLine("    if (app.documents.length === 0) { __aiExpTag = \"__AI_EXP_NODOC__\"; }");
                sb.AppendLine("    else {");
                sb.AppendLine("      var __doc = app.activeDocument;");
                sb.AppendLine("      var __ef = new File(\"" + jsPath + "\");");
                sb.AppendLine("      var __eopts = new JPEGSaveOptions();");
                sb.AppendLine("      __eopts.quality = 8;");
                sb.AppendLine("      var __needConv = (__doc.bitsPerChannel !== BitsPerChannelType.EIGHT) || (__doc.mode !== DocumentMode.RGB && __doc.mode !== DocumentMode.CMYK && __doc.mode !== DocumentMode.GRAYSCALE);");
                sb.AppendLine("      if (__needConv) {");
                sb.AppendLine("        var __tmp = __doc.duplicate(\"__ai_exp_tmp\", true);");
                sb.AppendLine("        try {");
                sb.AppendLine("          if (__tmp.mode === DocumentMode.BITMAP) { __tmp.changeMode(ChangeMode.GRAYSCALE); }");
                sb.AppendLine("          if (__tmp.mode !== DocumentMode.RGB) { __tmp.changeMode(ChangeMode.RGB); }");
                sb.AppendLine("          if (__tmp.bitsPerChannel !== BitsPerChannelType.EIGHT) { __tmp.bitsPerChannel = BitsPerChannelType.EIGHT; }");
                sb.AppendLine("          __tmp.saveAs(__ef, __eopts, true);");
                sb.AppendLine("        } finally {");
                sb.AppendLine("          try { __tmp.close(SaveOptions.DONOTSAVECHANGES); } catch (__ec) {}");
                sb.AppendLine("          try { app.activeDocument = __doc; } catch (__er) {}");
                sb.AppendLine("        }");
                sb.AppendLine("      } else {");
                sb.AppendLine("        __doc.saveAs(__ef, __eopts, true);");
                sb.AppendLine("      }");
                sb.AppendLine("      __aiExpTag = \"__AI_EXP_OK__:\" + __ef.fsName;");
                sb.AppendLine("    }");
                sb.AppendLine("  } catch (__ee) {");
                sb.AppendLine("    __aiExpTag = \"__AI_EXP_ERR__:\" + (__ee && __ee.name ? __ee.name : \"Error\") + \" (export_jpg): \" + (__ee && __ee.message ? __ee.message : String(__ee));");
                sb.AppendLine("  } finally {");
                sb.AppendLine("    try { if (__prevDlgExp !== null) app.displayDialogs = __prevDlgExp; } catch (__de1) {}");
                sb.AppendLine("  }");
                sb.AppendLine("}");
                sb.Append("String(__aiOut)" + histSuffixExpr + " + \"\\n__AI_EXP_SEP__\" + __aiExpTag;");
            }
            else if (applyWrap)
            {
                sb.Append("String(" + outExpr + ")" + histSuffixExpr + ";");
            }
            else
            {
                sb.Append(outExpr + ";");
            }
            return sb.ToString();
        }

        private static void ParseAdobeJsxCombinedOutput(
            string rawOut,
            string fullExportPath,
            bool expectHistoryMarker,
            out string resultText,
            out string exportedPath,
            out string exportErr,
            out bool historyWrapped)
        {
            resultText = rawOut ?? "";
            exportedPath = null;
            exportErr = null;
            historyWrapped = false;

            if (!string.IsNullOrEmpty(fullExportPath))
            {
                int sepIdx = resultText.LastIndexOf(AdobeExportSeparator, StringComparison.Ordinal);
                if (sepIdx >= 0)
                {
                    string tag = resultText.Substring(sepIdx + AdobeExportSeparator.Length).Trim();
                    resultText = resultText.Substring(0, sepIdx);

                    if (tag.StartsWith("__AI_EXP_ERR__:", StringComparison.Ordinal))
                    {
                        exportErr = tag.Substring("__AI_EXP_ERR__:".Length).Trim();
                    }
                    else if (string.Equals(tag, "__AI_EXP_NODOC__", StringComparison.Ordinal))
                    {
                        exportErr = "NO_ACTIVE_DOCUMENT";
                    }
                    else if (tag.StartsWith("__AI_EXP_OK__:", StringComparison.Ordinal))
                    {
                        string fsName = tag.Substring("__AI_EXP_OK__:".Length).Trim();
                        if (!string.IsNullOrEmpty(fsName) && File.Exists(fsName))
                        {
                            exportedPath = fsName;
                        }
                        else
                        {
                            exportedPath = fullExportPath;
                        }
                    }
                }
            }

            if (expectHistoryMarker)
            {
                int histIdx = resultText.LastIndexOf(AdobeHistorySeparator, StringComparison.Ordinal);
                if (histIdx >= 0)
                {
                    string histFlag = resultText.Substring(histIdx + AdobeHistorySeparator.Length).Trim();
                    resultText = resultText.Substring(0, histIdx);
                    historyWrapped = string.Equals(histFlag, "1", StringComparison.Ordinal);
                }
            }
        }

        private static void AttachMappedErrorFields(
            Dictionary<string, object> errRes,
            string mode,
            string errMsg,
            ScriptSourceMap map,
            int lineOffset)
        {
            string srcFile = null;
            int srcLine = 0;
            string codeCtx = null;

            int reportedLine;
            if (WorkerEngine.TryExtractReportedLine(errMsg, out reportedLine))
            {
                int adjusted = reportedLine - lineOffset;
                if (adjusted < 1) adjusted = 1;
                if (WorkerEngine.BuildMappedErrorContext(map, adjusted, out srcFile, out srcLine, out codeCtx))
                {
                    if (!string.IsNullOrEmpty(srcFile)) errRes["source_file"] = srcFile;
                    if (srcLine > 0) errRes["source_line"] = srcLine;
                    if (!string.IsNullOrEmpty(codeCtx)) errRes["code_context"] = codeCtx;
                }
            }

            errRes["recovery_hint"] = WorkerEngine.BuildContextualScriptRecoveryHint(mode, errMsg, srcFile, srcLine);
        }

        private Dictionary<string, object> HandleAdobeJsx(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            if (IsPanicStopRequested())
            {
                sw.Stop();
                return BuildPanicAbortedResponse("adobe_jsx", sw.ElapsedMilliseconds);
            }
            string app = GetString(p, "app", "photoshop").Trim().ToLowerInvariant();
            if (app.Length == 0 || app == "ps" || app == "photoshop.application" || app == "adobe photoshop")
            {
                app = "photoshop";
            }
            else if (app == "ai" || app == "illustrator.application" || app == "adobe illustrator")
            {
                app = "illustrator";
            }

            string progId;
            if (app == "photoshop")
            {
                progId = "Photoshop.Application";
            }
            else if (app == "illustrator")
            {
                progId = "Illustrator.Application";
            }
            else
            {
                return BuildError(
                    "adobe_jsx",
                    "INVALID_ADOBE_APP",
                    "Unsupported adobe_jsx app: '" + app + "'.",
                    "Specifica app: 'photoshop' | 'illustrator'.");
            }

            string code = GetString(p, "code", "");
            if (code.Trim().Length == 0) code = GetString(p, "script", "");
            if (code.Trim().Length == 0) code = GetString(p, "jsx", "");
            if (code.Trim().Length == 0) code = GetString(p, "extendscript", "");
            string filePath = GetString(p, "file_path", "").Trim();
            string rootSourceName = "<inline>";
            string rootBaseDir = null;

            if (code.Trim().Length == 0 && filePath.Length > 0)
            {
                string resolvedFile;
                string pathErrCode;
                string pathErrMsg;
                if (!WorkerEngine.TryResolveAllowedScriptPath(filePath, null, false, out resolvedFile, out pathErrCode, out pathErrMsg, true))
                {
                    Dictionary<string, object> nf = BuildError(
                        "adobe_jsx",
                        pathErrCode ?? "FILE_PATH_DENIED",
                        pathErrMsg ?? ("Denied or missing JSX script file: " + filePath),
                        string.Equals(pathErrCode, "FILE_PATH_DENIED", StringComparison.Ordinal)
                            ? "Place adobe_jsx script files (.jsx/.js/.txt) inside plugin recipes/, Temp, brain scratch/, or active workspace."
                            : "Verifica file_path oppure passa il codice ExtendScript direttamente nel parametro 'code'.");
                    nf["app"] = app;
                    return nf;
                }
                try
                {
                    FileInfo fi = new FileInfo(resolvedFile);
                    if (fi.Length > WorkerEngine.ScriptMaxMergedBytes)
                    {
                        Dictionary<string, object> szErr = BuildError(
                            "adobe_jsx",
                            "SCRIPT_TOO_LONG",
                            "JSX script file exceeds maximum allowed size of 256 KB.",
                            "Reduce script file size under 256 KB or split into smaller steps.");
                        szErr["app"] = app;
                        return szErr;
                    }
                    code = File.ReadAllText(resolvedFile, Encoding.UTF8);
                    rootSourceName = Path.GetFileName(resolvedFile);
                    rootBaseDir = Path.GetDirectoryName(resolvedFile);
                }
                catch (Exception ex)
                {
                    Dictionary<string, object> ioErr = BuildError(
                        "adobe_jsx",
                        "FILE_READ_FAILED",
                        "Unable to read JSX script file: " + ex.Message,
                        "Controlla permessi e percorso di file_path.");
                    ioErr["app"] = app;
                    return ioErr;
                }
            }

            if (code.Trim().Length == 0)
            {
                Dictionary<string, object> miss = BuildError(
                    "adobe_jsx",
                    "MISSING_SCRIPT",
                    "Missing JSX code: provide 'code' or 'file_path'.",
                    "Passa il codice ExtendScript in 'code' oppure un percorso valido in 'file_path'.");
                miss["app"] = app;
                return miss;
            }

            // OPT-1: Expand @cu-include directives & build exact source map
            ScriptDirectiveExpansionResult expanded = WorkerEngine.ExpandScriptDirectives(code, rootSourceName, rootBaseDir, true);
            if (!expanded.Ok)
            {
                sw.Stop();
                Dictionary<string, object> incErr = BuildError(
                    "adobe_jsx",
                    expanded.ErrorCode ?? "INCLUDE_ERROR",
                    expanded.ErrorMessage ?? "Failed to expand @cu-include directive.",
                    expanded.RecoveryHint ?? "Verify @cu-include path and whitelist rules.");
                incErr["app"] = app;
                incErr["duration_ms"] = sw.ElapsedMilliseconds;
                return incErr;
            }

            // OPT-2: Split optional @cu-step directives (zero pause_ms)
            ScriptStepSplitResult stepSplit = WorkerEngine.SplitScriptSteps(expanded.ExpandedCode, expanded.SourceMap, true);

            bool defaultWrap = (app == "photoshop");
            bool wrapHistory = GetBool(p, "wrap_history", defaultWrap);
            bool applyWrap = (app == "photoshop" && wrapHistory);
            string historyName = GetString(p, "history_name", "AI Edit");
            if (string.IsNullOrEmpty(historyName)) historyName = "AI Edit";
            string exportJpgPath = GetString(p, "export_jpg_path", "").Trim();
            string fullExportPath = null;
            if (app == "photoshop" && exportJpgPath.Length > 0)
            {
                fullExportPath = Path.GetFullPath(exportJpgPath);
                try
                {
                    string parentDir = Path.GetDirectoryName(fullExportPath);
                    if (!string.IsNullOrEmpty(parentDir) && !Directory.Exists(parentDir))
                    {
                        Directory.CreateDirectory(parentDir);
                    }
                }
                catch
                {
                }
            }

            int timeoutMs = ClampInt(GetInt(p, "timeout_ms", 45000), 1000, 90000);

            string resultText = "";
            string exportedPath = null;
            string exportErr = null;
            bool anyHistoryWrapped = false;
            bool notRunning = false;
            List<Dictionary<string, object>> stepsExecuted = stepSplit.HasSteps ? new List<Dictionary<string, object>>() : null;
            int failedStepIndex = -1;
            string failedStepLabel = null;
            ScriptSourceMap failedStepMap = expanded.SourceMap;

            bool isColdStart;
            bool guardRegistered;
            BeginComOperationGuard(progId, timeoutMs, out isColdStart, out guardRegistered);
            bool opSucceeded = false;

            Exception staEx;
            bool aborted;
            bool completed;
            bool stepAborted = false;
            try
            {
                completed = RunInStaWithTimeout(delegate()
                {
                    object adobeApp = null;
                    try
                    {
                        try
                        {
                            adobeApp = Marshal.GetActiveObject(progId);
                        }
                        catch
                        {
                            adobeApp = null;
                        }

                        if (adobeApp == null)
                        {
                            notRunning = true;
                            return;
                        }

                        if (!stepSplit.HasSteps)
                        {
                            // Single COM DoJavaScript call (includes inline JPG export when requested!)
                            string finalCode = BuildAdobeJsxEnvelope(expanded.ExpandedCode, applyWrap, historyName, fullExportPath);
                            object jsOut = ComCall(adobeApp, "DoJavaScript", finalCode);
                            string rawOut = jsOut != null ? jsOut.ToString() : "";
                            ParseAdobeJsxCombinedOutput(rawOut, fullExportPath, applyWrap, out resultText, out exportedPath, out exportErr, out anyHistoryWrapped);
                        }
                        else
                        {
                            for (int s = 0; s < stepSplit.Steps.Count; s++)
                            {
                                if (IsPanicStopRequested())
                                {
                                    stepAborted = true;
                                    return;
                                }
                                ScriptStepSegment seg = stepSplit.Steps[s];
                                bool isLast = (s == stepSplit.Steps.Count - 1);
                                string stepExport = isLast ? fullExportPath : null;
                                string stepHistName = applyWrap ? seg.Label : historyName;
                                string stepEnvelope = BuildAdobeJsxEnvelope(seg.Code, applyWrap, stepHistName, stepExport);

                                Stopwatch stepSw = Stopwatch.StartNew();
                                object jsOut = ComCall(adobeApp, "DoJavaScript", stepEnvelope);
                                stepSw.Stop();

                                string rawOut = jsOut != null ? jsOut.ToString() : "";
                                string stepText;
                                string stepExpPath;
                                string stepExpErr;
                                bool stepHistWrapped;
                                ParseAdobeJsxCombinedOutput(rawOut, stepExport, applyWrap, out stepText, out stepExpPath, out stepExpErr, out stepHistWrapped);
                                if (stepHistWrapped) anyHistoryWrapped = true;

                                bool stepFailed = stepText.StartsWith("__AI_JSX_ERR__:", StringComparison.Ordinal);
                                Dictionary<string, object> stepRec = new Dictionary<string, object>();
                                stepRec["label"] = seg.Label;
                                stepRec["ok"] = !stepFailed;
                                stepRec["duration_ms"] = stepSw.ElapsedMilliseconds;
                                if (stepFailed)
                                {
                                    string shortStepErr = stepText.Substring("__AI_JSX_ERR__:".Length).Trim();
                                    if (shortStepErr.Length > 512) shortStepErr = shortStepErr.Substring(0, 509) + "...";
                                    if (shortStepErr.Length > 0) stepRec["error"] = shortStepErr;
                                    stepsExecuted.Add(stepRec);

                                    resultText = stepText;
                                    failedStepIndex = s;
                                    failedStepLabel = seg.Label;
                                    failedStepMap = seg.SourceMap;
                                    return; // Fail-fast immediately
                                }
                                else
                                {
                                    bool dummyTrunc;
                                    string compactStepRes = TruncateUtf8((stepText ?? "").Trim(), 512, out dummyTrunc);
                                    if (compactStepRes.Length > 0) stepRec["result"] = compactStepRes;
                                    stepsExecuted.Add(stepRec);
                                    resultText = stepText;
                                    if (isLast)
                                    {
                                        exportedPath = stepExpPath;
                                        exportErr = stepExpErr;
                                    }
                                }
                            }
                        }
                    }
                    finally
                    {
                        SafeReleaseCom(adobeApp);
                    }
                }, timeoutMs, out staEx, out aborted);

                opSucceeded = completed && !aborted && !stepAborted && !notRunning && staEx == null &&
                              !resultText.StartsWith("__AI_JSX_ERR__:", StringComparison.Ordinal) && exportErr == null;
            }
            finally
            {
                EndComOperationGuard(isColdStart, guardRegistered, opSucceeded);
            }

            sw.Stop();

            if (aborted || stepAborted || IsPanicStopRequested())
            {
                Dictionary<string, object> abRes = BuildPanicAbortedResponse("adobe_jsx", sw.ElapsedMilliseconds);
                abRes["app"] = app;
                if (stepsExecuted != null && stepsExecuted.Count > 0) abRes["steps_executed"] = stepsExecuted;
                return abRes;
            }

            if (!completed)
            {
                Dictionary<string, object> timeoutRes = BuildError(
                    "adobe_jsx",
                    "COM_TIMEOUT",
                    "Adobe JSX execution timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.",
                    WorkerEngine.BuildContextualScriptRecoveryHint("adobe_jsx", "COM_TIMEOUT timed out", null, 0));
                timeoutRes["app"] = app;
                if (stepsExecuted != null && stepsExecuted.Count > 0) timeoutRes["steps_executed"] = stepsExecuted;
                timeoutRes["duration_ms"] = sw.ElapsedMilliseconds;
                return timeoutRes;
            }

            if (notRunning)
            {
                string launchExe = ResolveLaunchExeHintForProgId(progId);
                Dictionary<string, object> nrRes = BuildError(
                    "adobe_jsx",
                    "COM_APP_NOT_RUNNING",
                    progId + " is not currently running.",
                    progId + " non e in esecuzione: avvialo con cu_run(action:\"launch_app\", command:\"" + launchExe + "\", reuse_existing:true, snapshot_after:false) e verifica con cu_script(mode:\"com_discover\") prima di riprovare.");
                nrRes["app"] = app;
                nrRes["duration_ms"] = sw.ElapsedMilliseconds;
                return nrRes;
            }

            if (staEx != null)
            {
                Exception root = UnwrapException(staEx);
                Dictionary<string, object> errRes = BuildError(
                    "adobe_jsx",
                    "ADOBE_JSX_FAILED",
                    "Adobe DoJavaScript failed: " + root.Message,
                    "");
                AttachMappedErrorFields(errRes, "adobe_jsx", root.Message, failedStepMap, 0);
                errRes["app"] = app;
                if (stepsExecuted != null && stepsExecuted.Count > 0) errRes["steps_executed"] = stepsExecuted;
                errRes["duration_ms"] = sw.ElapsedMilliseconds;
                return errRes;
            }

            if (resultText.StartsWith("__AI_JSX_ERR__:", StringComparison.Ordinal))
            {
                string errMsg = resultText.Substring("__AI_JSX_ERR__:".Length).Trim();
                if (errMsg.Length == 0) errMsg = "ExtendScript execution failed.";
                Dictionary<string, object> jsxErrRes = BuildError(
                    "adobe_jsx",
                    "ADOBE_JSX_FAILED",
                    errMsg,
                    "");
                AttachMappedErrorFields(jsxErrRes, "adobe_jsx", errMsg, failedStepMap, 0);
                jsxErrRes["app"] = app;
                if (failedStepIndex >= 0)
                {
                    jsxErrRes["failed_step_index"] = failedStepIndex;
                    if (!string.IsNullOrEmpty(failedStepLabel)) jsxErrRes["failed_step_label"] = failedStepLabel;
                }
                if (stepsExecuted != null && stepsExecuted.Count > 0) jsxErrRes["steps_executed"] = stepsExecuted;
                jsxErrRes["duration_ms"] = sw.ElapsedMilliseconds;
                return jsxErrRes;
            }

            bool resultTruncated;
            string cappedResultText = TruncateUtf8(resultText ?? "", AdobeJsxMaxResultBytes, out resultTruncated);

            if (exportErr != null)
            {
                bool isNoDoc = string.Equals(exportErr, "NO_ACTIVE_DOCUMENT", StringComparison.Ordinal);
                if (exportErr.Length == 0) exportErr = "Photoshop export_jpg_path failed.";
                Dictionary<string, object> expErrRes = BuildError(
                    "adobe_jsx",
                    isNoDoc ? "NO_ACTIVE_DOCUMENT" : "ADOBE_JSX_FAILED",
                    isNoDoc ? "export_jpg_path failed: no active Photoshop document is open." : exportErr,
                    isNoDoc
                        ? "Open or create a document before using export_jpg_path (or omit export_jpg_path when closing/without an active document)."
                        : "Verify that export_jpg_path is writable and that an active Photoshop document is open.");
                expErrRes["app"] = app;
                expErrRes["export_error"] = exportErr;
                if (!string.IsNullOrEmpty(cappedResultText)) expErrRes["result_text"] = cappedResultText;
                if (resultTruncated) expErrRes["truncated"] = true;
                if (applyWrap) expErrRes["history_wrapped"] = anyHistoryWrapped;
                if (stepsExecuted != null && stepsExecuted.Count > 0) expErrRes["steps_executed"] = stepsExecuted;
                expErrRes["duration_ms"] = sw.ElapsedMilliseconds;
                return expErrRes;
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["mode"] = "adobe_jsx";
            res["app"] = app;
            if (!string.IsNullOrEmpty(cappedResultText)) res["result_text"] = cappedResultText;
            if (resultTruncated) res["truncated"] = true;
            if (applyWrap) res["history_wrapped"] = anyHistoryWrapped;
            if (!string.IsNullOrEmpty(exportedPath))
            {
                res["exported_path"] = exportedPath;
                Dictionary<string, object> verifySummary = WorkerEngine.BuildVisualVerifySummary(exportedPath, "jsx_export:" + app);
                if (verifySummary != null)
                {
                    res["verify_summary"] = verifySummary;
                }
            }
            if (expanded.IncludedFiles.Count > 0) res["included_files"] = expanded.IncludedFiles;
            if (stepsExecuted != null && stepsExecuted.Count > 0) res["steps_executed"] = stepsExecuted;
            res["duration_ms"] = sw.ElapsedMilliseconds;
            return res;
        }

        // ====================================================================
        // D. mode: "deeplink" (Bozze Sicure WhatsApp / Telegram / Mailto)
        // ====================================================================
        private Dictionary<string, object> HandleDeepLink(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            if (IsPanicStopRequested())
            {
                sw.Stop();
                return BuildPanicAbortedResponse("deeplink", sw.ElapsedMilliseconds);
            }
            string rawUrl = GetString(p, "url", "");
            string finalUrl = rawUrl;

            if (finalUrl.Trim().Length == 0)
            {
                string app = GetString(p, "app", "").Trim().ToLowerInvariant();
                if (app == "whatsapp")
                {
                    string phoneRaw = GetString(p, "phone", "");
                    string text = GetString(p, "text", "");
                    if (ContainsForbiddenUrlControlChars(phoneRaw) || ContainsForbiddenUrlControlChars(text))
                    {
                        return BuildError(
                            "deeplink",
                            "INVALID_DEEPLINK_URL",
                            "Control characters (CR/LF/NUL) are not allowed in deeplink parameters.",
                            "Rimuovi caratteri \\r, \\n o \\0 dai parametri del deeplink.");
                    }

                    string cleanPhone = CleanPhoneNumber(phoneRaw);
                    List<string> qParts = new List<string>();
                    if (cleanPhone.Length > 0)
                    {
                        qParts.Add("phone=" + Uri.EscapeDataString(cleanPhone));
                    }
                    if (text.Length > 0)
                    {
                        qParts.Add("text=" + Uri.EscapeDataString(text));
                    }
                    if (qParts.Count == 0)
                    {
                        return BuildError(
                            "deeplink",
                            "MISSING_PARAM",
                            "WhatsApp deeplink requires 'phone' and/or 'text'.",
                            "Specifica 'phone' e/o 'text' oppure 'url' diretta con schema whatsapp://.");
                    }
                    finalUrl = "whatsapp://send?" + string.Join("&", qParts.ToArray());
                }
                else if (app == "telegram")
                {
                    string username = GetString(p, "username", "").Trim();
                    string text = GetString(p, "text", "");
                    if (ContainsForbiddenUrlControlChars(username) || ContainsForbiddenUrlControlChars(text))
                    {
                        return BuildError(
                            "deeplink",
                            "INVALID_DEEPLINK_URL",
                            "Control characters (CR/LF/NUL) are not allowed in deeplink parameters.",
                            "Rimuovi caratteri \\r, \\n o \\0 dai parametri del deeplink.");
                    }

                    while (username.StartsWith("@", StringComparison.Ordinal))
                    {
                        username = username.Substring(1);
                    }

                    if (username.Length > 0)
                    {
                        finalUrl = "tg://resolve?domain=" + Uri.EscapeDataString(username);
                        if (text.Length > 0)
                        {
                            finalUrl += "&text=" + Uri.EscapeDataString(text);
                        }
                    }
                    else if (text.Length > 0)
                    {
                        finalUrl = "tg://msg?text=" + Uri.EscapeDataString(text);
                    }
                    else
                    {
                        return BuildError(
                            "deeplink",
                            "MISSING_PARAM",
                            "Telegram deeplink requires 'username' and/or 'text'.",
                            "Specifica 'username' e/o 'text' oppure 'url' diretta con schema tg://.");
                    }
                }
                else if (app == "mailto")
                {
                    string to = GetString(p, "to", "").Trim();
                    string subject = GetString(p, "subject", "");
                    string body = GetString(p, "body", "");
                    if (ContainsForbiddenUrlControlChars(to) ||
                        ContainsForbiddenUrlControlChars(subject) ||
                        ContainsForbiddenUrlControlChars(body))
                    {
                        return BuildError(
                            "deeplink",
                            "INVALID_DEEPLINK_URL",
                            "Control characters (CR/LF/NUL) are not allowed in deeplink parameters.",
                            "Rimuovi caratteri \\r, \\n o \\0 dai parametri del deeplink.");
                    }

                    if (to.IndexOfAny(new char[] { '?', '&', '#' }) >= 0)
                    {
                        return BuildError(
                            "deeplink",
                            "INVALID_DEEPLINK_URL",
                            "Invalid characters in mailto 'to' recipient.",
                            "Passa solo l'indirizzo email in 'to' e usa 'subject'/'body' separati.");
                    }

                    if (to.Length == 0 && subject.Length == 0 && body.Length == 0)
                    {
                        return BuildError(
                            "deeplink",
                            "MISSING_PARAM",
                            "Mailto deeplink requires at least 'to', 'subject', or 'body'.",
                            "Specifica 'to', 'subject' e/o 'body'.");
                    }

                    finalUrl = "mailto:" + to;
                    List<string> qParts = new List<string>();
                    if (subject.Length > 0) qParts.Add("subject=" + Uri.EscapeDataString(subject));
                    if (body.Length > 0) qParts.Add("body=" + Uri.EscapeDataString(body));
                    if (qParts.Count > 0)
                    {
                        finalUrl += "?" + string.Join("&", qParts.ToArray());
                    }
                }
                else
                {
                    return BuildError(
                        "deeplink",
                        "MISSING_PARAM",
                        "Provide either 'url' or 'app' ('whatsapp' | 'telegram' | 'mailto').",
                        "Specifica 'url' con schema whatsapp://, tg:// o mailto:, oppure 'app' strutturato.");
                }
            }

            if (ContainsForbiddenUrlControlChars(finalUrl))
            {
                return BuildError(
                    "deeplink",
                    "INVALID_DEEPLINK_URL",
                    "Control characters (CR/LF/NUL) are blocked in deeplink URL.",
                    "Rimuovi caratteri \\r, \\n o \\0 dall'URL.");
            }

            string trimmedUrl = finalUrl.Trim();
            Uri parsedUri;
            if (!Uri.TryCreate(trimmedUrl, UriKind.Absolute, out parsedUri) || parsedUri == null)
            {
                return BuildError(
                    "deeplink",
                    "DISALLOWED_SCHEME",
                    "Invalid or disallowed deeplink URI.",
                    BuildDisallowedSchemeHint(trimmedUrl));
            }

            string scheme = (parsedUri.Scheme ?? "").ToLowerInvariant();
            if (scheme != "whatsapp" && scheme != "tg" && scheme != "mailto")
            {
                return BuildError(
                    "deeplink",
                    "DISALLOWED_SCHEME",
                    "Scheme '" + scheme + ":' is not allowed in deeplink.",
                    BuildDisallowedSchemeHint(trimmedUrl));
            }

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(trimmedUrl);
                psi.UseShellExecute = true;
                Process proc = Process.Start(psi);
                if (proc != null)
                {
                    try { proc.Dispose(); } catch { }
                }
            }
            catch (Exception ex)
            {
                Dictionary<string, object> launchErr = BuildError(
                    "deeplink",
                    "DEEPLINK_LAUNCH_FAILED",
                    "Failed to launch deeplink URI: " + ex.Message,
                    "Verifica che l'app associata allo schema '" + scheme + ":' sia installata e registrata su Windows.");
                launchErr["scheme"] = scheme;
                launchErr["duration_ms"] = sw.ElapsedMilliseconds;
                return launchErr;
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["mode"] = "deeplink";
            res["scheme"] = scheme;
            res["note"] = "draft_opened_not_sent";
            res["duration_ms"] = sw.ElapsedMilliseconds;
            return res;
        }

        private static bool LooksLikeLocalWindowsPath(string s)
        {
            if (string.IsNullOrEmpty(s)) return false;
            string t = s.Trim();
            if (t.StartsWith("file:", StringComparison.OrdinalIgnoreCase)) return true;
            if (t.StartsWith("\\\\", StringComparison.Ordinal)) return true;
            if (t.Length >= 3 &&
                ((t[0] >= 'A' && t[0] <= 'Z') || (t[0] >= 'a' && t[0] <= 'z')) &&
                t[1] == ':' &&
                (t[2] == '\\' || t[2] == '/'))
            {
                return true;
            }
            return false;
        }

        private static string BuildDisallowedSchemeHint(string originalUrl)
        {
            if (LooksLikeLocalWindowsPath(originalUrl))
            {
                string displayPath = (originalUrl ?? "").Trim();
                if (displayPath.StartsWith("file:///", StringComparison.OrdinalIgnoreCase))
                {
                    displayPath = displayPath.Substring(8).Replace('/', '\\');
                }
                else if (displayPath.StartsWith("file://", StringComparison.OrdinalIgnoreCase))
                {
                    displayPath = "\\\\" + displayPath.Substring(7).Replace('/', '\\');
                }
                return "Local files and folders are not allowed in deeplink. Use cu_run with action:'launch_app', command:'explorer.exe', args:'" + displayPath + "' instead.";
            }
            return "Solo schemi sicuri whatsapp://, tg:// e mailto: sono consentiti in deeplink.";
        }

        // ====================================================================
        // E. mode: "recipe_help" (Caricamento Lazy Archivio Ricette COM)
        // ====================================================================
        private static string FuzzyResolveRecipeName(string requestedName, List<string> availableRecipes)
        {
            if (string.IsNullOrEmpty(requestedName) || availableRecipes == null || availableRecipes.Count == 0)
            {
                return null;
            }

            // 1. Exact case-insensitive match
            for (int i = 0; i < availableRecipes.Count; i++)
            {
                if (string.Equals(availableRecipes[i], requestedName, StringComparison.OrdinalIgnoreCase))
                {
                    return availableRecipes[i];
                }
            }

            // 2. Prefix match (shortest wins on multiple matches)
            string bestPrefix = null;
            for (int i = 0; i < availableRecipes.Count; i++)
            {
                string cand = availableRecipes[i];
                if (cand != null && cand.StartsWith(requestedName, StringComparison.OrdinalIgnoreCase))
                {
                    if (bestPrefix == null || cand.Length < bestPrefix.Length)
                    {
                        bestPrefix = cand;
                    }
                }
            }
            if (bestPrefix != null)
            {
                return bestPrefix;
            }

            // 3. Substring match (shortest wins on multiple matches)
            string bestSub = null;
            for (int i = 0; i < availableRecipes.Count; i++)
            {
                string cand = availableRecipes[i];
                if (cand != null && cand.IndexOf(requestedName, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    if (bestSub == null || cand.Length < bestSub.Length)
                    {
                        bestSub = cand;
                    }
                }
            }
            return bestSub;
        }

        private Dictionary<string, object> HandleRecipeHelp(Dictionary<string, object> p)
        {
            Stopwatch sw = Stopwatch.StartNew();
            string name = GetString(p, "name", "list").Trim();

            bool recipesDirFound;
            Dictionary<string, RecipeDescriptor> mergedRecipes = LoadAllMergedRecipes(out recipesDirFound);
            List<string> availableRecipes = GetSortedRecipeNames(mergedRecipes);

            if (name.Length == 0 || string.Equals(name, "list", StringComparison.OrdinalIgnoreCase))
            {
                sw.Stop();
                Dictionary<string, object> listRes = new Dictionary<string, object>();
                listRes["ok"] = true;
                listRes["mode"] = "recipe_help";
                listRes["available_recipes"] = availableRecipes;
                listRes["recipes_dir_found"] = recipesDirFound;
                listRes["duration_ms"] = sw.ElapsedMilliseconds;
                return listRes;
            }

            RecipeDescriptor desc = null;
            string lowerName = name.ToLowerInvariant();
            if (RecipeNameRegex.IsMatch(name))
            {
                mergedRecipes.TryGetValue(lowerName, out desc);
            }

            if (desc == null)
            {
                string compactAliasKey = lowerName.Replace(" ", "").Replace("-", "").Replace("_", "");
                string aliasTarget = null;
                if ((RecipeNameAliases.TryGetValue(lowerName, out aliasTarget) ||
                     RecipeNameAliases.TryGetValue(compactAliasKey, out aliasTarget)) &&
                    !string.IsNullOrEmpty(aliasTarget))
                {
                    mergedRecipes.TryGetValue(aliasTarget.ToLowerInvariant(), out desc);
                }
            }

            if (desc == null && !RecipeNameRegex.IsMatch(name))
            {
                Dictionary<string, object> invalidRes = BuildError(
                    "recipe_help",
                    "INVALID_RECIPE_NAME",
                    "Invalid recipe name: '" + name + "'.",
                    "Usa solo caratteri alfanumerici, '_' o '-' (1..64 char) oppure name:'list'.");
                invalidRes["available_recipes"] = availableRecipes;
                invalidRes["duration_ms"] = sw.ElapsedMilliseconds;
                return invalidRes;
            }

            if (desc == null)
            {
                string fuzzyMatch = FuzzyResolveRecipeName(name, availableRecipes);
                if (!string.IsNullOrEmpty(fuzzyMatch))
                {
                    mergedRecipes.TryGetValue(fuzzyMatch.ToLowerInvariant(), out desc);
                }
            }

            if (desc == null || string.IsNullOrEmpty(desc.FilePath) || !File.Exists(desc.FilePath))
            {
                Dictionary<string, object> nfRes = BuildError(
                    "recipe_help",
                    "RECIPE_NOT_FOUND",
                    "Recipe '" + name + "' not found in recipes directories.",
                    "Scegli una ricetta presente in available_recipes oppure esegui mode:'com_discover'.");
                nfRes["name"] = name;
                nfRes["available_recipes"] = availableRecipes;
                nfRes["recipes_dir_found"] = recipesDirFound;
                nfRes["duration_ms"] = sw.ElapsedMilliseconds;
                return nfRes;
            }

            name = desc.Name;
            const int MaxRecipeBytes = 12288;
            bool truncated = false;
            string content = "";
            try
            {
                content = ReadUtf8FileCapped(desc.FilePath, MaxRecipeBytes, out truncated);
            }
            catch (Exception ex)
            {
                Dictionary<string, object> ioErr = BuildError(
                    "recipe_help",
                    "RECIPE_READ_FAILED",
                    "Failed to read recipe '" + name + "': " + ex.Message,
                    "Controlla i permessi di lettura su " + desc.FilePath + ".");
                ioErr["name"] = name;
                ioErr["duration_ms"] = sw.ElapsedMilliseconds;
                return ioErr;
            }

            sw.Stop();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["mode"] = "recipe_help";
            res["name"] = name;
            if (!string.IsNullOrEmpty(desc.Source))
            {
                res["source"] = desc.Source;
            }
            if (desc.HasMeta)
            {
                if (!string.IsNullOrEmpty(desc.Status))
                {
                    res["recipe_status"] = desc.Status;
                }
                if (!IsEmptyMetaField(desc.LastUsed))
                {
                    res["recipe_last_used"] = desc.LastUsed;
                }
                if (!IsEmptyMetaField(desc.ChatId))
                {
                    res["recipe_chat_id"] = desc.ChatId;
                }
                if (string.Equals(desc.Status, "BOZZA", StringComparison.OrdinalIgnoreCase))
                {
                    if (IsEmptyMetaField(desc.ChatId))
                    {
                        res["recipe_action_hint"] = "BOZZA mai usata: prima di operare esegui python tools/recipe_tracker.py mark-used " + name + " --chat-id <CONVERSATION_ID> --json (registra in Tier 3 senza toccare Engine).";
                    }
                    else
                    {
                        res["recipe_action_hint"] = "BOZZA usata in chat " + desc.ChatId + ": se diversa dalla chat corrente, esegui python tools/recipe_tracker.py start-upgrade " + name + " --current-chat-id <CONVERSATION_ID> --json; se should_upgrade=true spawna subagente 'self' in parallelo su transcript_path (protocollo SKILL_COMPUTER_USE_COWORKING Sez. 9) e avvisa l'utente dell'ottimizzazione una tantum.";
                    }
                }
                else if (string.Equals(desc.Status, "IN_AGGIORNAMENTO", StringComparison.OrdinalIgnoreCase))
                {
                    res["recipe_action_hint"] = "Ottimizzazione ricetta gia in corso in background: procedi usando queste istruzioni (o verifica con recipe_tracker.py start-upgrade se bloccata >15min).";
                }
            }
            res["content"] = content;
            res["truncated"] = truncated;
            res["duration_ms"] = sw.ElapsedMilliseconds;
            return res;
        }

        // ====================================================================
        // F. mode: "com_inspect" (Esplorazione Dinamica ProgID Sconosciuti)
        // ====================================================================
        private Dictionary<string, object> HandleComInspect(Dictionary<string, object> p)
        {
            string progId = GetString(p, "prog_id", "").Trim();
            if (!ProgIdRegex.IsMatch(progId))
            {
                return BuildError(
                    "com_inspect",
                    "INVALID_PROG_ID",
                    "Invalid or missing 'prog_id'.",
                    "Fornisci un ProgID COM valido (es. 'Excel.Application', 'Shell.Application', regex ^[a-zA-Z0-9._-]{2,120}$).");
            }

            string filter = GetString(p, "filter", "").Trim();
            if (filter.Length > 120)
            {
                filter = filter.Substring(0, 120);
            }
            bool attachOnly = GetBool(p, "attach_only", true);
            int timeoutMs = ClampInt(GetInt(p, "timeout_ms", 10000), 1000, 20000);

            StringBuilder ps = new StringBuilder();
            ps.AppendLine("$ErrorActionPreference = 'Stop'");
            ps.AppendLine("$ProgressPreference = 'SilentlyContinue'");
            ps.AppendLine("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8");
            ps.AppendLine("$progId = '" + EscapePowerShellSingleQuoted(progId) + "'");
            ps.AppendLine("$filter = '" + EscapePowerShellSingleQuoted(filter) + "'");
            ps.AppendLine("$attachOnly = " + (attachOnly ? "$true" : "$false"));
            ps.AppendLine("$obj = $null");
            ps.AppendLine("try {");
            ps.AppendLine("  if ($attachOnly) {");
            ps.AppendLine("    $obj = [Runtime.InteropServices.Marshal]::GetActiveObject($progId)");
            ps.AppendLine("  } else {");
            ps.AppendLine("    $obj = New-Object -ComObject $progId");
            ps.AppendLine("  }");
            ps.AppendLine("  $members = $obj | Get-Member -MemberType Method,Property");
            ps.AppendLine("  if ($filter.Length -gt 0) {");
            ps.AppendLine("    $members = $members | Where-Object { $_.Name -like ('*' + $filter + '*') }");
            ps.AppendLine("  }");
            ps.AppendLine("  $list = @($members)");
            ps.AppendLine("  $max = 80");
            ps.AppendLine("  $shown = 0");
            ps.AppendLine("  foreach ($m in $list) {");
            ps.AppendLine("    if ($shown -ge $max) { break }");
            ps.AppendLine("    $def = [string]$m.Definition");
            ps.AppendLine("    $def = $def -replace \"`r|`n\", ' '");
            ps.AppendLine("    $line = ([string]$m.MemberType) + '|' + ([string]$m.Name) + '|' + $def");
            ps.AppendLine("    if ($line.Length -gt 120) { $line = $line.Substring(0, 120) }");
            ps.AppendLine("    Write-Output $line");
            ps.AppendLine("    $shown++");
            ps.AppendLine("  }");
            ps.AppendLine("  if ($list.Count -gt $max) {");
            ps.AppendLine("    Write-Output '__COM_INSPECT_TRUNCATED__'");
            ps.AppendLine("  }");
            ps.AppendLine("} finally {");
            ps.AppendLine("  if ($null -ne $obj) {");
            ps.AppendLine("    try { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($obj) } catch {}");
            ps.AppendLine("  }");
            ps.AppendLine("}");

            bool isColdStart = false;
            bool guardRegistered = false;
            if (!attachOnly)
            {
                BeginComOperationGuard(progId, timeoutMs, out isColdStart, out guardRegistered);
            }
            bool opSucceeded = false;
            PowerShellExecResult exec;
            try
            {
                exec = RunPowerShellEncoded(ps.ToString(), timeoutMs, 32768);
                opSucceeded = (!exec.Aborted && !exec.TimedOut && exec.ExitCode == 0);
            }
            finally
            {
                EndComOperationGuard(isColdStart, guardRegistered, opSucceeded);
            }

            if (exec.Aborted || IsPanicStopRequested())
            {
                Dictionary<string, object> abRes = BuildPanicAbortedResponse("com_inspect", exec.DurationMs);
                abRes["prog_id"] = progId;
                return abRes;
            }

            if (exec.TimedOut)
            {
                Dictionary<string, object> tRes = BuildError(
                    "com_inspect",
                    "COM_TIMEOUT",
                    "com_inspect timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms for '" + progId + "'.",
                    "Verifica che il server COM non sia bloccato da una dialog modale o aumenta timeout_ms (max 20000).");
                tRes["prog_id"] = progId;
                tRes["duration_ms"] = exec.DurationMs;
                return tRes;
            }

            if (exec.ExitCode != 0)
            {
                string errMsg = !string.IsNullOrEmpty(exec.Stderr) ? exec.Stderr.Trim() : ("PowerShell exited with code " + exec.ExitCode.ToString(CultureInfo.InvariantCulture));
                bool isNotRunning = attachOnly &&
                    (errMsg.IndexOf("0x800401E3", StringComparison.OrdinalIgnoreCase) >= 0 ||
                     errMsg.IndexOf("MK_E_UNAVAILABLE", StringComparison.OrdinalIgnoreCase) >= 0 ||
                     errMsg.IndexOf("Operation unavailable", StringComparison.OrdinalIgnoreCase) >= 0 ||
                     errMsg.IndexOf("Operazione non disponibile", StringComparison.OrdinalIgnoreCase) >= 0);

                Dictionary<string, object> failRes = BuildError(
                    "com_inspect",
                    isNotRunning ? "COM_APP_NOT_RUNNING" : "COM_INSPECT_FAILED",
                    errMsg,
                    isNotRunning
                        ? "L'applicazione '" + progId + "' non e attualmente attiva: avviala con cu_run(action:\"launch_app\", command:\"" + ResolveLaunchExeHintForProgId(progId) + "\", reuse_existing:true, snapshot_after:false) e verifica con cu_script(mode:\"com_discover\"), oppure imposta attach_only:false se il ProgID e istanziabile in sicurezza."
                        : "Verifica il ProgID con mode:'com_discover' oppure controlla che il componente COM esponga una TypeLib/IDispatch.");
                failRes["prog_id"] = progId;
                failRes["duration_ms"] = exec.DurationMs;
                return failRes;
            }

            List<string> members = new List<string>();
            bool truncated = exec.Truncated;
            string[] lines = (exec.Stdout ?? "").Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i].Trim();
                if (line.Length == 0) continue;
                if (string.Equals(line, "__COM_INSPECT_TRUNCATED__", StringComparison.Ordinal))
                {
                    truncated = true;
                    continue;
                }
                if (members.Count < 80)
                {
                    members.Add(line);
                }
                else
                {
                    truncated = true;
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["mode"] = "com_inspect";
            res["prog_id"] = progId;
            res["members_count"] = members.Count;
            res["members"] = members;
            res["truncated"] = truncated;
            res["duration_ms"] = exec.DurationMs;
            return res;
        }

        // ====================================================================
        // G. mode: "com_eval" (Snippet COM Dinamico con Guardie Anti-Abuso)
        // ====================================================================
        private static string BuildComEvalScriptWithPrelude(string body, string progId, out int preludeLineCount)
        {
            preludeLineCount = 0;
            StringBuilder scriptBuf = new StringBuilder((body != null ? body.Length : 0) + 256);
            if (!string.IsNullOrEmpty(progId) &&
                body.IndexOf("New-Object", StringComparison.OrdinalIgnoreCase) < 0 &&
                body.IndexOf("GetActiveObject", StringComparison.OrdinalIgnoreCase) < 0)
            {
                string escProgId = EscapePowerShellSingleQuoted(progId);
                scriptBuf.AppendLine("$ErrorActionPreference = 'Stop'");
                scriptBuf.AppendLine("$app = $null");
                scriptBuf.AppendLine("try { $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject('" + escProgId + "') } catch {}");
                scriptBuf.AppendLine("if ($null -eq $app) { $app = New-Object -ComObject '" + escProgId + "' }");
                scriptBuf.AppendLine("$com = $app");
                scriptBuf.AppendLine("$obj = $app");
                preludeLineCount = 6;
            }
            scriptBuf.Append(body);
            return scriptBuf.ToString();
        }

        private Dictionary<string, object> HandleComEval(Dictionary<string, object> p)
        {
            Stopwatch totalSw = Stopwatch.StartNew();
            if (IsPanicStopRequested())
            {
                totalSw.Stop();
                return BuildPanicAbortedResponse("com_eval", totalSw.ElapsedMilliseconds);
            }
            string script = GetString(p, "script", "");
            if (script.Trim().Length == 0) script = GetString(p, "code", "");
            string filePath = GetString(p, "file_path", "").Trim();
            string rootSourceName = "<inline>";
            string rootBaseDir = null;

            // OPT-7: Support file_path for com_eval (validated against whitelist)
            if (script.Trim().Length == 0 && filePath.Length > 0)
            {
                string resolvedFile;
                string pathErrCode;
                string pathErrMsg;
                if (!WorkerEngine.TryResolveAllowedScriptPath(filePath, null, false, out resolvedFile, out pathErrCode, out pathErrMsg))
                {
                    return BuildError(
                        "com_eval",
                        pathErrCode ?? "FILE_PATH_DENIED",
                        pathErrMsg ?? ("Denied or missing script file: " + filePath),
                        string.Equals(pathErrCode, "FILE_PATH_DENIED", StringComparison.Ordinal)
                            ? "Place com_eval script files (.ps1/.txt) inside plugin recipes/, Temp, brain scratch/, or active workspace."
                            : "Verify file_path exists or pass inline PowerShell in 'script'.");
                }

                try
                {
                    FileInfo fi = new FileInfo(resolvedFile);
                    if (fi.Length > WorkerEngine.ScriptMaxMergedBytes)
                    {
                        return BuildError(
                            "com_eval",
                            "SCRIPT_TOO_LONG",
                            "Script file exceeds maximum allowed size of 256 KB.",
                            "Reduce script file size under 256 KB or split into smaller steps.");
                    }
                    script = File.ReadAllText(resolvedFile, Encoding.UTF8);
                    rootSourceName = Path.GetFileName(resolvedFile);
                    rootBaseDir = Path.GetDirectoryName(resolvedFile);
                }
                catch (Exception ex)
                {
                    return BuildError(
                        "com_eval",
                        "FILE_READ_FAILED",
                        "Unable to read com_eval script file: " + ex.Message,
                        "Check read permissions for file_path.");
                }
            }

            if (script.Trim().Length == 0)
            {
                return BuildError(
                    "com_eval",
                    "MISSING_SCRIPT",
                    "Missing required parameter 'script' (or 'file_path') for com_eval.",
                    "Passa uno snippet PowerShell COM nel parametro 'script' (max 4000 caratteri) oppure un file consentito in 'file_path'.");
            }

            if (filePath.Length == 0 && script.Length > 4000)
            {
                return BuildError(
                    "com_eval",
                    "SCRIPT_TOO_LONG",
                    "Script exceeds maximum length of 4000 characters (got " + script.Length.ToString(CultureInfo.InvariantCulture) + ").",
                    "Riduci lo script sotto i 4000 caratteri, usa 'file_path', oppure suddividilo in passi mirati.");
            }

            // OPT-1: Expand @cu-include directives & build exact source map
            ScriptDirectiveExpansionResult expanded = WorkerEngine.ExpandScriptDirectives(script, rootSourceName, rootBaseDir, false);
            if (!expanded.Ok)
            {
                return BuildError(
                    "com_eval",
                    expanded.ErrorCode ?? "INCLUDE_ERROR",
                    expanded.ErrorMessage ?? "Failed to expand @cu-include directive.",
                    expanded.RecoveryHint ?? "Verify @cu-include path and whitelist rules.");
            }

            // Security guard evaluated on expanded code (prevents bypass via @cu-include or file_path)
            for (int i = 0; i < ComEvalBlockedRules.Length; i++)
            {
                if (ComEvalBlockedRules[i].Pattern.IsMatch(expanded.ExpandedCode))
                {
                    Dictionary<string, object> blocked = BuildError(
                        "com_eval",
                        "COM_EVAL_BLOCKED",
                        "Script blocked by com_eval security guard (matched forbidden pattern: " + ComEvalBlockedRules[i].Label + ").",
                        "com_eval consente solo automazione COM locale sicura: comandi di rete, eliminazione distruttiva, modifica account/Defender o offuscamento sono vietati.");
                    blocked["matched_pattern"] = ComEvalBlockedRules[i].Label;
                    return blocked;
                }
            }

            string progId = GetString(p, "prog_id", GetString(p, "progid", "")).Trim();
            if (progId.Length > 0 && !ProgIdRegex.IsMatch(progId))
            {
                return BuildError(
                    "com_eval",
                    "INVALID_PROG_ID",
                    "Invalid 'prog_id': '" + progId + "'.",
                    "Fornisci un ProgID COM valido (es. 'Excel.Application', 'Shell.Application', regex ^[a-zA-Z0-9._-]{2,120}$).");
            }

            int timeoutMs = ClampInt(GetInt(p, "timeout_ms", 30000), 1000, 60000);

            string guardProgId = !string.IsNullOrEmpty(progId) ? progId : ExtractInlineProgIdFromScript(expanded.ExpandedCode);
            bool isColdStart = false;
            bool guardRegistered = false;
            if (!string.IsNullOrEmpty(guardProgId))
            {
                BeginComOperationGuard(guardProgId, timeoutMs, out isColdStart, out guardRegistered);
            }
            bool opSucceeded = false;

            try
            {
                // OPT-2: Split optional @cu-step directives (zero pause_ms)
                ScriptStepSplitResult stepSplit = WorkerEngine.SplitScriptSteps(expanded.ExpandedCode, expanded.SourceMap, false);
                if (!stepSplit.HasSteps)
                {
                    if (IsPanicStopRequested())
                    {
                        totalSw.Stop();
                        return BuildPanicAbortedResponse("com_eval", totalSw.ElapsedMilliseconds);
                    }
                    int preludeLineCount;
                    string fullScript = BuildComEvalScriptWithPrelude(expanded.ExpandedCode, progId, out preludeLineCount);
                    PowerShellExecResult exec = RunPowerShellEncoded(fullScript, timeoutMs, 8192);

                    if (exec.Aborted || IsPanicStopRequested())
                    {
                        totalSw.Stop();
                        Dictionary<string, object> abRes = BuildPanicAbortedResponse("com_eval", totalSw.ElapsedMilliseconds);
                        if (!string.IsNullOrEmpty(exec.Stdout)) abRes["stdout"] = exec.Stdout;
                        if (expanded.IncludedFiles.Count > 0) abRes["included_files"] = expanded.IncludedFiles;
                        return abRes;
                    }

                    bool ok = (!exec.TimedOut && exec.ExitCode == 0);
                    opSucceeded = ok;
                    Dictionary<string, object> res = new Dictionary<string, object>();
                    res["ok"] = ok;
                    res["mode"] = "com_eval";
                    res["exit_code"] = exec.TimedOut ? -1 : exec.ExitCode;
                    res["stdout"] = exec.Stdout;
                    if (!string.IsNullOrWhiteSpace(exec.Stderr))
                    {
                        res["stderr"] = exec.Stderr;
                    }
                    if (exec.Truncated) res["truncated"] = true;
                    if (expanded.IncludedFiles.Count > 0) res["included_files"] = expanded.IncludedFiles;
                    res["duration_ms"] = exec.DurationMs;

                    if (exec.TimedOut)
                    {
                        res["error_code"] = "COM_EVAL_TIMEOUT";
                        res["error"] = "com_eval timed out after " + timeoutMs.ToString(CultureInfo.InvariantCulture) + "ms.";
                        res["recovery_hint"] = WorkerEngine.BuildContextualScriptRecoveryHint("com_eval", "COM_EVAL_TIMEOUT timed out", null, 0);
                    }
                    else if (exec.ExitCode != 0)
                    {
                        res["error_code"] = "COM_EVAL_FAILED";
                        string stderrText = !string.IsNullOrEmpty(exec.Stderr) ? exec.Stderr.Trim() : "";
                        res["error"] = stderrText.Length > 0
                            ? stderrText
                            : ("PowerShell exited with code " + exec.ExitCode.ToString(CultureInfo.InvariantCulture) + ".");
                        AttachMappedErrorFields(res, "com_eval", stderrText, expanded.SourceMap, preludeLineCount);
                    }

                    return res;
                }

                // Stepped @cu-step execution (fail-fast, zero pause_ms)
                List<Dictionary<string, object>> stepsExecuted = new List<Dictionary<string, object>>();
                StringBuilder combinedStdout = new StringBuilder();
                bool anyTruncated = false;

                for (int s = 0; s < stepSplit.Steps.Count; s++)
                {
                    if (IsPanicStopRequested())
                    {
                        totalSw.Stop();
                        Dictionary<string, object> abRes = BuildPanicAbortedResponse("com_eval", totalSw.ElapsedMilliseconds);
                        if (stepsExecuted.Count > 0) abRes["steps_executed"] = stepsExecuted;
                        string outSoFarAb = combinedStdout.ToString();
                        if (outSoFarAb.Length > 0) abRes["stdout"] = outSoFarAb;
                        if (expanded.IncludedFiles.Count > 0) abRes["included_files"] = expanded.IncludedFiles;
                        return abRes;
                    }

                    ScriptStepSegment seg = stepSplit.Steps[s];
                    int remainingMs = timeoutMs - (int)totalSw.ElapsedMilliseconds;
                    if (remainingMs < 500) remainingMs = 500;

                    int stepPreludeLines;
                    string stepScript = BuildComEvalScriptWithPrelude(seg.Code, progId, out stepPreludeLines);
                    PowerShellExecResult stepExec = RunPowerShellEncoded(stepScript, remainingMs, 8192);
                    if (stepExec.Truncated) anyTruncated = true;

                    if (stepExec.Aborted || IsPanicStopRequested())
                    {
                        totalSw.Stop();
                        Dictionary<string, object> abRes = BuildPanicAbortedResponse("com_eval", totalSw.ElapsedMilliseconds);
                        if (stepsExecuted.Count > 0) abRes["steps_executed"] = stepsExecuted;
                        string outSoFarAb = combinedStdout.ToString();
                        if (outSoFarAb.Length > 0) abRes["stdout"] = outSoFarAb;
                        if (expanded.IncludedFiles.Count > 0) abRes["included_files"] = expanded.IncludedFiles;
                        return abRes;
                    }

                    bool stepOk = (!stepExec.TimedOut && stepExec.ExitCode == 0);
                    string trimmedOut = (stepExec.Stdout ?? "").Trim();
                    if (trimmedOut.Length > 0)
                    {
                        if (combinedStdout.Length > 0) combinedStdout.Append('\n');
                        combinedStdout.Append(trimmedOut);
                    }

                    Dictionary<string, object> stepRec = new Dictionary<string, object>();
                    stepRec["label"] = seg.Label;
                    stepRec["ok"] = stepOk;
                    stepRec["duration_ms"] = stepExec.DurationMs;

                    if (stepOk)
                    {
                        bool dummyTrunc;
                        string compactRes = TruncateUtf8(trimmedOut, 1024, out dummyTrunc);
                        if (compactRes.Length > 0) stepRec["result"] = compactRes;
                        stepsExecuted.Add(stepRec);
                    }
                    else
                    {
                        string stepErrText = stepExec.TimedOut
                            ? ("Step '" + seg.Label + "' timed out after " + remainingMs.ToString(CultureInfo.InvariantCulture) + "ms.")
                            : (!string.IsNullOrEmpty(stepExec.Stderr) ? stepExec.Stderr.Trim() : ("PowerShell exited with code " + stepExec.ExitCode.ToString(CultureInfo.InvariantCulture) + "."));
                        string shortErr = stepErrText.Length > 512 ? (stepErrText.Substring(0, 509) + "...") : stepErrText;
                        if (shortErr.Length > 0) stepRec["error"] = shortErr;
                        stepsExecuted.Add(stepRec);

                        totalSw.Stop();
                        Dictionary<string, object> failRes = new Dictionary<string, object>();
                        failRes["ok"] = false;
                        failRes["mode"] = "com_eval";
                        failRes["exit_code"] = stepExec.TimedOut ? -1 : stepExec.ExitCode;
                        failRes["error_code"] = stepExec.TimedOut ? "COM_EVAL_TIMEOUT" : "COM_EVAL_FAILED";
                        failRes["error"] = stepErrText;
                        failRes["failed_step_index"] = s;
                        failRes["failed_step_label"] = seg.Label;
                        failRes["steps_executed"] = stepsExecuted;
                        string outSoFar = combinedStdout.ToString();
                        if (outSoFar.Length > 0) failRes["stdout"] = outSoFar;
                        if (!string.IsNullOrWhiteSpace(stepExec.Stderr)) failRes["stderr"] = stepExec.Stderr;
                        if (expanded.IncludedFiles.Count > 0) failRes["included_files"] = expanded.IncludedFiles;
                        failRes["duration_ms"] = totalSw.ElapsedMilliseconds;

                        if (stepExec.TimedOut)
                        {
                            failRes["recovery_hint"] = WorkerEngine.BuildContextualScriptRecoveryHint("com_eval", "COM_EVAL_TIMEOUT timed out", null, 0);
                        }
                        else
                        {
                            AttachMappedErrorFields(failRes, "com_eval", stepErrText, seg.SourceMap, stepPreludeLines);
                        }
                        return failRes;
                    }
                }

                opSucceeded = true;
                totalSw.Stop();
                bool finalTrunc;
                string finalStdout = TruncateUtf8(combinedStdout.ToString(), 8192, out finalTrunc);
                if (finalTrunc) anyTruncated = true;

                Dictionary<string, object> okRes = new Dictionary<string, object>();
                okRes["ok"] = true;
                okRes["mode"] = "com_eval";
                okRes["exit_code"] = 0;
                okRes["stdout"] = finalStdout;
                if (anyTruncated) okRes["truncated"] = true;
                if (expanded.IncludedFiles.Count > 0) okRes["included_files"] = expanded.IncludedFiles;
                okRes["steps_executed"] = stepsExecuted;
                okRes["duration_ms"] = totalSw.ElapsedMilliseconds;
                return okRes;
            }
            finally
            {
                EndComOperationGuard(isColdStart, guardRegistered, opSucceeded);
            }
        }

        // ====================================================================
        // Infrastructure Helpers: PowerShell Async Runner, Recipes Path, STA, COM
        // ====================================================================
        private static readonly Regex CliXmlErrorNodeRegex = new Regex(
            "<S\\s+S=\"Error\">(.*?)</S>",
            RegexOptions.Singleline | RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static string DecodeCliXmlErrorText(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string s = raw
                .Replace("_x000D__x000A_", "\n")
                .Replace("_x000D_", "")
                .Replace("_x000A_", "\n")
                .Replace("_x0009_", "\t")
                .Replace("&lt;", "<")
                .Replace("&gt;", ">")
                .Replace("&quot;", "\"")
                .Replace("&apos;", "'")
                .Replace("&amp;", "&");
            return s;
        }

        private static string CleanPowerShellStderr(string rawStderr)
        {
            if (string.IsNullOrEmpty(rawStderr)) return "";
            int cliIdx = rawStderr.IndexOf("#< CLIXML", StringComparison.OrdinalIgnoreCase);
            if (cliIdx < 0)
            {
                return rawStderr.Trim();
            }

            StringBuilder cleaned = new StringBuilder();
            if (cliIdx > 0)
            {
                string prefix = rawStderr.Substring(0, cliIdx).Trim();
                if (prefix.Length > 0)
                {
                    cleaned.AppendLine(prefix);
                }
            }

            string xmlPart = rawStderr.Substring(cliIdx);
            MatchCollection matches = CliXmlErrorNodeRegex.Matches(xmlPart);
            for (int i = 0; i < matches.Count; i++)
            {
                string decoded = DecodeCliXmlErrorText(matches[i].Groups[1].Value);
                if (!string.IsNullOrEmpty(decoded))
                {
                    cleaned.Append(decoded);
                }
            }

            if (matches.Count == 0)
            {
                // Fallback: extract any <S S="..."> text nodes or strip XML tags completely so #< CLIXML never leaks
                MatchCollection anyNodes = Regex.Matches(xmlPart, "<S\\s+S=\"[^\"]+\">(.*?)</S>", RegexOptions.Singleline | RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
                for (int i = 0; i < anyNodes.Count; i++)
                {
                    string decoded = DecodeCliXmlErrorText(anyNodes[i].Groups[1].Value);
                    if (!string.IsNullOrEmpty(decoded))
                    {
                        cleaned.Append(decoded);
                    }
                }
            }

            string finalStr = cleaned.ToString().Trim();
            if (finalStr.IndexOf("#< CLIXML", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                finalStr = Regex.Replace(finalStr, "#<\\s*CLIXML.*", "", RegexOptions.Singleline | RegexOptions.IgnoreCase).Trim();
            }
            return finalStr;
        }

        private PowerShellExecResult RunPowerShellEncoded(string psScript, int timeoutMs, int maxOutputBytes)
        {
            if (IsPanicStopRequested())
            {
                PowerShellExecResult ab = new PowerShellExecResult();
                ab.Aborted = true;
                ab.Stdout = "";
                ab.Stderr = "";
                ab.ExitCode = -1;
                return ab;
            }
            PowerShellExecResult persistentRes = _persistentPsRunner.Execute(psScript, timeoutMs, maxOutputBytes, _stopEvent);
            if (persistentRes != null && (persistentRes.Aborted || !persistentRes.InfraFailed))
            {
                persistentRes.Stderr = CleanPowerShellStderr(persistentRes.Stderr ?? "");
                return persistentRes;
            }
            return RunPowerShellEncodedOneShot(psScript, timeoutMs, maxOutputBytes);
        }

        private PowerShellExecResult RunPowerShellEncodedOneShot(string psScript, int timeoutMs, int maxOutputBytes)
        {
            Stopwatch sw = Stopwatch.StartNew();
            PowerShellExecResult result = new PowerShellExecResult();
            result.Stdout = "";
            result.Stderr = "";
            result.ExitCode = -1;

            if (IsPanicStopRequested())
            {
                result.Aborted = true;
                sw.Stop();
                result.DurationMs = sw.ElapsedMilliseconds;
                return result;
            }

            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(psScript));

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = "powershell.exe";
            psi.Arguments = "-NoProfile -NonInteractive -STA -ExecutionPolicy Bypass -EncodedCommand " + encoded;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;

            Process proc = null;
            try
            {
                proc = new Process();
                proc.StartInfo = psi;
                proc.Start();

                string stdoutCaptured = "";
                string stderrCaptured = "";
                bool stdoutTruncated = false;
                bool stderrTruncated = false;

                Thread outThread = new Thread(new ThreadStart(delegate()
                {
                    stdoutCaptured = ReadStreamCapped(proc.StandardOutput, maxOutputBytes, out stdoutTruncated);
                }));
                Thread errThread = new Thread(new ThreadStart(delegate()
                {
                    stderrCaptured = ReadStreamCapped(proc.StandardError, maxOutputBytes, out stderrTruncated);
                }));
                outThread.IsBackground = true;
                errThread.IsBackground = true;
                outThread.Start();
                errThread.Start();

                bool exited = false;
                while (sw.ElapsedMilliseconds < timeoutMs)
                {
                    if (IsPanicStopRequested())
                    {
                        result.Aborted = true;
                        try { proc.Kill(); } catch { }
                        break;
                    }
                    int slice = (int)Math.Min(50L, Math.Max(1L, (long)timeoutMs - sw.ElapsedMilliseconds));
                    if (proc.WaitForExit(slice))
                    {
                        exited = true;
                        break;
                    }
                }

                if (result.Aborted)
                {
                    try { outThread.Join(300); } catch { }
                    try { errThread.Join(300); } catch { }
                }
                else if (!exited)
                {
                    result.TimedOut = true;
                    try { proc.Kill(); } catch { }
                    try { outThread.Join(500); } catch { }
                    try { errThread.Join(500); } catch { }
                }
                else
                {
                    try { outThread.Join(1500); } catch { }
                    try { errThread.Join(1500); } catch { }
                    try { result.ExitCode = proc.ExitCode; } catch { result.ExitCode = -1; }
                }

                result.Stdout = stdoutCaptured ?? "";
                result.Stderr = CleanPowerShellStderr(stderrCaptured ?? "");
                result.Truncated = stdoutTruncated || stderrTruncated;
            }
            catch (Exception ex)
            {
                result.ExitCode = -1;
                result.Stderr = ex.Message;
            }
            finally
            {
                if (proc != null)
                {
                    try { proc.Dispose(); } catch { }
                }
            }

            sw.Stop();
            result.DurationMs = sw.ElapsedMilliseconds;
            return result;
        }

        private static string ReadStreamCapped(StreamReader reader, int maxBytes, out bool truncated)
        {
            truncated = false;
            if (reader == null) return "";

            StringBuilder sb = new StringBuilder();
            int collectedBytes = 0;
            char[] buf = new char[1024];

            try
            {
                while (true)
                {
                    int n = reader.Read(buf, 0, buf.Length);
                    if (n <= 0) break;

                    if (truncated)
                    {
                        // Continua a drenare lo stream fino a EOF per evitare deadlock della pipe
                        continue;
                    }

                    int chunkBytes = Encoding.UTF8.GetByteCount(buf, 0, n);
                    if (collectedBytes + chunkBytes <= maxBytes)
                    {
                        sb.Append(buf, 0, n);
                        collectedBytes += chunkBytes;
                    }
                    else
                    {
                        int remaining = maxBytes - collectedBytes;
                        if (remaining > 0)
                        {
                            bool dummy;
                            string piece = new string(buf, 0, n);
                            sb.Append(TruncateUtf8(piece, remaining, out dummy));
                        }
                        truncated = true;
                    }
                }
            }
            catch
            {
            }

            return sb.ToString();
        }

        private sealed class RecipeDescriptor
        {
            public string Name;
            public string FilePath;
            public string Source; // "" (base recipes/com/), "external", or "user_override"
            public bool HasMeta;
            public string Status;
            public string InterfaceType;
            public string[] Processes;
            public string EngineRev;
            public string LastUsed;
            public string ChatId;
        }

        private sealed class CachedRecipeMeta
        {
            public DateTime LastWriteUtc;
            public bool HasMeta;
            public string Status;
            public string InterfaceType;
            public string[] Processes;
            public string EngineRev;
            public string LastUsed;
            public string ChatId;
        }

        private static readonly object RecipeMetaCacheLock = new object();
        private static readonly Dictionary<string, CachedRecipeMeta> RecipeMetaCache = new Dictionary<string, CachedRecipeMeta>(StringComparer.OrdinalIgnoreCase);

        private static bool IsEmptyMetaField(string value)
        {
            if (string.IsNullOrEmpty(value)) return true;
            string v = value.Trim().ToLowerInvariant();
            return v.Length == 0 || v == "nessuno" || v == "mai utilizzato" || v == "none" || v == "null" || v == "n/a";
        }

        private static CachedRecipeMeta ReadRecipeMetadataCached(string filePath)
        {
            CachedRecipeMeta empty = new CachedRecipeMeta();
            if (string.IsNullOrEmpty(filePath) || !File.Exists(filePath))
            {
                return empty;
            }

            DateTime mtime = DateTime.MinValue;
            try
            {
                mtime = File.GetLastWriteTimeUtc(filePath);
            }
            catch
            {
                return empty;
            }

            lock (RecipeMetaCacheLock)
            {
                CachedRecipeMeta cached;
                if (RecipeMetaCache.TryGetValue(filePath, out cached) && cached.LastWriteUtc == mtime)
                {
                    return cached;
                }
            }

            CachedRecipeMeta parsed = ParseRecipeMetadataHeader(filePath, mtime);
            lock (RecipeMetaCacheLock)
            {
                RecipeMetaCache[filePath] = parsed;
            }
            return parsed;
        }

        private static CachedRecipeMeta ParseRecipeMetadataHeader(string filePath, DateTime mtime)
        {
            CachedRecipeMeta meta = new CachedRecipeMeta();
            meta.LastWriteUtc = mtime;
            try
            {
                bool dummyTrunc;
                string head = ReadUtf8FileCapped(filePath, 640, out dummyTrunc);
                if (string.IsNullOrEmpty(head)) return meta;
                string trimmed = head.TrimStart();
                if (!trimmed.StartsWith("<!--", StringComparison.Ordinal)) return meta;

                int startMarker = trimmed.IndexOf("RECIPE_META", StringComparison.OrdinalIgnoreCase);
                if (startMarker < 0 || startMarker > 24) return meta;
                int endMarker = trimmed.IndexOf("-->", startMarker, StringComparison.Ordinal);
                if (endMarker < 0) return meta;

                string block = trimmed.Substring(startMarker + "RECIPE_META".Length, endMarker - (startMarker + "RECIPE_META".Length));
                string[] lines = block.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                meta.HasMeta = true;
                for (int i = 0; i < lines.Length; i++)
                {
                    string ln = lines[i].Trim();
                    int colonIdx = ln.IndexOf(':');
                    if (colonIdx <= 0) continue;
                    string key = ln.Substring(0, colonIdx).Trim().ToUpperInvariant();
                    string val = ln.Substring(colonIdx + 1).Trim();
                    if (key == "STATO") meta.Status = val.ToUpperInvariant();
                    else if (key == "INTERFACCIA") meta.InterfaceType = val;
                    else if (key == "ENGINE_REV") meta.EngineRev = val;
                    else if (key == "ULTIMO_UTILIZZO") meta.LastUsed = val;
                    else if (key == "CHAT_ID") meta.ChatId = val;
                    else if (key == "PROCESSI")
                    {
                        string[] rawProcs = val.Split(new char[] { ',', ';', '|' }, StringSplitOptions.RemoveEmptyEntries);
                        List<string> procList = new List<string>();
                        for (int j = 0; j < rawProcs.Length; j++)
                        {
                            string tok = rawProcs[j].Trim().ToLowerInvariant();
                            if (tok.EndsWith(".exe")) tok = tok.Substring(0, tok.Length - 4);
                            if (tok.Length > 0) procList.Add(tok);
                        }
                        meta.Processes = procList.ToArray();
                    }
                }
            }
            catch
            {
            }
            return meta;
        }

        private static string FindRecipesComDirectory()
        {
            string envRoot = Environment.GetEnvironmentVariable("CU_PLUGIN_ROOT");
            if (!string.IsNullOrWhiteSpace(envRoot))
            {
                try
                {
                    string envCom = Path.Combine(Path.Combine(envRoot.Trim().Trim('"'), "recipes"), "com");
                    if (Directory.Exists(envCom))
                    {
                        return envCom;
                    }
                }
                catch
                {
                }
            }

            string found = SearchRecipesSubdirUpwards(AppDomain.CurrentDomain.BaseDirectory, 4, true);
            if (!string.IsNullOrEmpty(found))
            {
                return found;
            }
            return SearchRecipesSubdirUpwards(Environment.CurrentDirectory, 2, true);
        }

        private static string SearchRecipesSubdirUpwards(string startDir, int maxParentLevels, bool requireComSubdir)
        {
            if (string.IsNullOrEmpty(startDir))
            {
                return null;
            }

            try
            {
                DirectoryInfo dir = new DirectoryInfo(startDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                for (int level = 0; level <= maxParentLevels && dir != null; level++)
                {
                    string recipesRoot = Path.Combine(dir.FullName, "recipes");
                    string target = requireComSubdir ? Path.Combine(recipesRoot, "com") : recipesRoot;
                    if (Directory.Exists(target))
                    {
                        return target;
                    }
                    dir = dir.Parent;
                }
            }
            catch
            {
            }

            return null;
        }

        private static List<KeyValuePair<string, string>> ResolveExternalRecipeDirectories()
        {
            List<KeyValuePair<string, string>> dirs = new List<KeyValuePair<string, string>>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            // 1. Suite external recipes directory (<CU_PLUGIN_ROOT>\recipes or walk up ..\.. / ..)
            string suiteRecipesDir = null;
            string envPluginRoot = Environment.GetEnvironmentVariable("CU_PLUGIN_ROOT");
            if (!string.IsNullOrWhiteSpace(envPluginRoot))
            {
                try
                {
                    string cand = Path.Combine(envPluginRoot.Trim().Trim('"'), "recipes");
                    if (Directory.Exists(cand))
                    {
                        suiteRecipesDir = cand;
                    }
                }
                catch
                {
                }
            }
            if (string.IsNullOrEmpty(suiteRecipesDir))
            {
                suiteRecipesDir = SearchRecipesSubdirUpwards(AppDomain.CurrentDomain.BaseDirectory, 4, false);
            }
            if (string.IsNullOrEmpty(suiteRecipesDir))
            {
                suiteRecipesDir = SearchRecipesSubdirUpwards(Environment.CurrentDirectory, 2, false);
            }
            if (!string.IsNullOrEmpty(suiteRecipesDir) && Directory.Exists(suiteRecipesDir))
            {
                string fullSuite = Path.GetFullPath(suiteRecipesDir);
                if (seen.Add(fullSuite))
                {
                    dirs.Add(new KeyValuePair<string, string>(fullSuite, "external"));
                }
            }

            // 2. Customer/User override recipes directory (%BACKOFFICE_USER_DIR%\config\computer_use_recipes)
            string envUserDir = Environment.GetEnvironmentVariable("BACKOFFICE_USER_DIR");
            string resolvedUserDir = !string.IsNullOrWhiteSpace(envUserDir) ? envUserDir.Trim().Trim('"') : null;
            if (string.IsNullOrEmpty(resolvedUserDir) && !string.IsNullOrEmpty(suiteRecipesDir))
            {
                resolvedUserDir = AutoDiscoverUserRootFromSuiteRecipes(suiteRecipesDir);
            }

            if (!string.IsNullOrEmpty(resolvedUserDir))
            {
                try
                {
                    string userRecipes = Path.Combine(Path.Combine(resolvedUserDir, "config"), "computer_use_recipes");
                    if (Directory.Exists(userRecipes))
                    {
                        string fullUser = Path.GetFullPath(userRecipes);
                        if (seen.Add(fullUser))
                        {
                            dirs.Add(new KeyValuePair<string, string>(fullUser, "user_override"));
                        }
                    }
                }
                catch
                {
                }
            }

            return dirs;
        }

        private static string AutoDiscoverUserRootFromSuiteRecipes(string suiteRecipesDir)
        {
            try
            {
                DirectoryInfo cur = new DirectoryInfo(suiteRecipesDir);
                DirectoryInfo engineRoot = null;
                for (int i = 0; i < 5 && cur != null; i++)
                {
                    if (File.Exists(Path.Combine(cur.FullName, ".backoffice_workspace.json")) ||
                        Directory.Exists(Path.Combine(cur.FullName, "Procedure")))
                    {
                        engineRoot = cur;
                        break;
                    }
                    cur = cur.Parent;
                }
                if (engineRoot == null) return null;

                string pinFile = Path.Combine(engineRoot.FullName, ".backoffice_workspace.json");
                if (File.Exists(pinFile))
                {
                    string pinText = File.ReadAllText(pinFile, Encoding.UTF8);
                    Match m = Regex.Match(pinText, "\"(?:user_root|user_dir)\"\\s*:\\s*\"([^\"]+)\"", RegexOptions.IgnoreCase);
                    if (m.Success)
                    {
                        string raw = m.Groups[1].Value.Replace("\\\\", "\\").Trim();
                        string cand = Path.IsPathRooted(raw) ? raw : Path.GetFullPath(Path.Combine(engineRoot.FullName, raw));
                        if (Directory.Exists(cand)) return cand;
                    }
                }

                DirectoryInfo parent = engineRoot.Parent;
                if (parent != null && parent.Exists)
                {
                    DirectoryInfo[] siblings = parent.GetDirectories("back-office-utente*");
                    Array.Sort(siblings, delegate(DirectoryInfo a, DirectoryInfo b)
                    {
                        return string.Compare(a.Name, b.Name, StringComparison.OrdinalIgnoreCase);
                    });
                    for (int i = 0; i < siblings.Length; i++)
                    {
                        if (string.Equals(siblings[i].FullName, engineRoot.FullName, StringComparison.OrdinalIgnoreCase)) continue;
                        if (File.Exists(Path.Combine(siblings[i].FullName, ".backoffice-user.json")) &&
                            Directory.Exists(Path.Combine(Path.Combine(siblings[i].FullName, "config"), "computer_use_recipes")))
                        {
                            return siblings[i].FullName;
                        }
                    }
                }
            }
            catch
            {
            }
            return null;
        }

        private static void ScanRecipesIntoMap(
            string dirPath,
            string sourceLabel,
            Dictionary<string, RecipeDescriptor> targetMap)
        {
            if (string.IsNullOrEmpty(dirPath) || !Directory.Exists(dirPath))
            {
                return;
            }
            try
            {
                string[] files = Directory.GetFiles(dirPath, "*.md", SearchOption.TopDirectoryOnly);
                for (int i = 0; i < files.Length; i++)
                {
                    string baseName = Path.GetFileNameWithoutExtension(files[i]);
                    if (string.IsNullOrWhiteSpace(baseName)) continue;
                    string key = baseName.Trim().ToLowerInvariant();
                    if (key == "readme") continue;
                    if (!RecipeNameRegex.IsMatch(key)) continue;

                    CachedRecipeMeta meta = ReadRecipeMetadataCached(files[i]);
                    RecipeDescriptor desc = new RecipeDescriptor();
                    desc.Name = key;
                    desc.FilePath = files[i];
                    desc.Source = sourceLabel ?? "";
                    desc.HasMeta = meta.HasMeta;
                    desc.Status = meta.Status ?? "";
                    desc.InterfaceType = meta.InterfaceType ?? "";
                    desc.Processes = meta.Processes;
                    desc.EngineRev = meta.EngineRev ?? "";
                    desc.LastUsed = meta.LastUsed ?? "";
                    desc.ChatId = meta.ChatId ?? "";
                    targetMap[key] = desc;
                }
            }
            catch
            {
            }
        }

        private static Dictionary<string, RecipeDescriptor> LoadAllMergedRecipes(out bool recipesDirFound)
        {
            Dictionary<string, RecipeDescriptor> map = new Dictionary<string, RecipeDescriptor>(StringComparer.OrdinalIgnoreCase);
            recipesDirFound = false;

            // Tier 1: Base suite COM recipes (recipes/com/*.md -> source omitted for zero bloat)
            string comDir = FindRecipesComDirectory();
            if (!string.IsNullOrEmpty(comDir) && Directory.Exists(comDir))
            {
                recipesDirFound = true;
                ScanRecipesIntoMap(comDir, "", map);
            }

            // Tier 2 & 3: External suite recipes (<plugin_root>\recipes\*.md -> "external")
            //             and User Override recipes (%BACKOFFICE_USER_DIR%\config\computer_use_recipes\*.md -> "user_override")
            List<KeyValuePair<string, string>> extDirs = ResolveExternalRecipeDirectories();
            for (int i = 0; i < extDirs.Count; i++)
            {
                string dPath = extDirs[i].Key;
                string srcLabel = extDirs[i].Value;
                if (!string.IsNullOrEmpty(dPath) && Directory.Exists(dPath))
                {
                    recipesDirFound = true;
                    ScanRecipesIntoMap(dPath, srcLabel, map);
                }
            }

            return map;
        }

        private static List<string> GetSortedRecipeNames(Dictionary<string, RecipeDescriptor> map)
        {
            List<string> list = new List<string>();
            if (map != null)
            {
                foreach (KeyValuePair<string, RecipeDescriptor> kv in map)
                {
                    if (kv.Value != null && !string.IsNullOrEmpty(kv.Value.Name))
                    {
                        list.Add(kv.Value.Name);
                    }
                }
                list.Sort(StringComparer.OrdinalIgnoreCase);
            }
            return list;
        }

        private static readonly HashSet<string> IgnoredObserveShellProcesses = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "explorer", "shellexperiencehost", "searchhost", "startmenuexperiencehost",
            "textinputhost", "lockapp", "dwm", "taskmgr", "systemsettings"
        };

        private static readonly HashSet<string> GenericTitleMatchStopWords = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "generic", "shell", "gestionali", "italia", "pmi", "office", "live", "classic",
            "word", "access", "project", "visio", "calc", "writer", "notes", "mail"
        };

        private static Dictionary<string, string> CreateBinaryRecipeMap()
        {
            Dictionary<string, string> m = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            m["winword"] = "word_live";
            m["excel"] = "excel_live";
            m["powerpnt"] = "powerpoint_live";
            m["msaccess"] = "access_live";
            m["outlook"] = "outlook_live";
            m["photoshop"] = "photoshop";
            m["illustrator"] = "illustrator";
            m["acrobat"] = "acrobat_live";
            m["acrord32"] = "acrobat_live";
            m["acad"] = "autocad_live";
            m["sldworks"] = "solidworks_live";
            m["coreldrw"] = "coreldraw_live";
            m["saplogon"] = "sap_gui";
            m["scalc"] = "libreoffice_calc";
            m["swriter"] = "libreoffice_writer";
            m["visio"] = "visio_live";
            m["winproj"] = "project_live";
            m["whatsapp.root"] = "whatsapp";
            m["whatsapp"] = "whatsapp";
            m["telegram"] = "telegram";
            return m;
        }

        private static readonly Dictionary<string, string> BinaryRecipeMap = CreateBinaryRecipeMap();

        private static bool ContainsWordBoundary(string haystackLower, string needleLower)
        {
            if (string.IsNullOrEmpty(haystackLower) || string.IsNullOrEmpty(needleLower)) return false;
            int idx = 0;
            while (idx <= haystackLower.Length - needleLower.Length)
            {
                int found = haystackLower.IndexOf(needleLower, idx, StringComparison.Ordinal);
                if (found < 0) return false;
                bool leftOk = (found == 0) || !char.IsLetterOrDigit(haystackLower[found - 1]);
                int after = found + needleLower.Length;
                bool rightOk = (after >= haystackLower.Length) || !char.IsLetterOrDigit(haystackLower[after]);
                if (leftOk && rightOk) return true;
                idx = found + 1;
            }
            return false;
        }

        private static string FormatMatchedRecipeTag(RecipeDescriptor desc)
        {
            if (desc == null || string.IsNullOrEmpty(desc.Name)) return "";
            if (desc.HasMeta)
            {
                if (string.Equals(desc.Status, "IN_AGGIORNAMENTO", StringComparison.OrdinalIgnoreCase))
                {
                    return desc.Name + "|in_aggiornamento";
                }
                if (string.Equals(desc.Status, "BOZZA", StringComparison.OrdinalIgnoreCase))
                {
                    if (IsEmptyMetaField(desc.ChatId))
                    {
                        return desc.Name + "|bozza|mark_used";
                    }
                    return desc.Name + "|bozza|upgrade_chat:" + desc.ChatId.Trim();
                }
            }
            if (string.Equals(desc.Source, "user_override", StringComparison.OrdinalIgnoreCase))
            {
                return desc.Name + "|user";
            }
            return desc.Name;
        }

        internal static List<string> MatchRecipesForWindows(List<Dictionary<string, object>> windows)
        {
            List<string> results = new List<string>();
            if (windows == null || windows.Count == 0) return results;

            bool dummyDirFound;
            Dictionary<string, RecipeDescriptor> merged = LoadAllMergedRecipes(out dummyDirFound);
            if (merged == null || merged.Count == 0) return results;

            List<RecipeDescriptor> allDescriptors = new List<RecipeDescriptor>(merged.Values);
            HashSet<string> addedNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int wIdx = 0; wIdx < windows.Count && results.Count < 8; wIdx++)
            {
                Dictionary<string, object> w = windows[wIdx];
                if (w == null) continue;
                if (w.ContainsKey("is_shell") && w["is_shell"] is bool && (bool)w["is_shell"]) continue;
                if (w.ContainsKey("is_antigravity") && w["is_antigravity"] is bool && (bool)w["is_antigravity"]) continue;

                string rawProc = w.ContainsKey("process_name") && w["process_name"] != null ? w["process_name"].ToString().Trim() : "";
                string proc = rawProc.ToLowerInvariant();
                if (proc.EndsWith(".exe")) proc = proc.Substring(0, proc.Length - 4);
                if (string.IsNullOrEmpty(proc) || IgnoredObserveShellProcesses.Contains(proc)) continue;

                string titleLower = (w.ContainsKey("title") && w["title"] != null ? w["title"].ToString() : "").ToLowerInvariant();
                string combined = proc + " " + titleLower;

                // 1. Explicit PROCESSI metadata match
                for (int rIdx = 0; rIdx < allDescriptors.Count && results.Count < 8; rIdx++)
                {
                    RecipeDescriptor desc = allDescriptors[rIdx];
                    if (desc.Processes == null || desc.Processes.Length == 0) continue;
                    if (addedNames.Contains(desc.Name)) continue;
                    bool hit = false;
                    for (int pIdx = 0; pIdx < desc.Processes.Length; pIdx++)
                    {
                        string pt = desc.Processes[pIdx];
                        if (string.Equals(proc, pt, StringComparison.OrdinalIgnoreCase) ||
                            (pt.Length >= 4 && ContainsWordBoundary(titleLower, pt)))
                        {
                            hit = true;
                            break;
                        }
                    }
                    if (hit && addedNames.Add(desc.Name))
                    {
                        string tag = FormatMatchedRecipeTag(desc);
                        if (!string.IsNullOrEmpty(tag)) results.Add(tag);
                    }
                }

                // 2. Binary map match
                string mappedRecipe;
                if (BinaryRecipeMap.TryGetValue(proc, out mappedRecipe))
                {
                    RecipeDescriptor desc;
                    if (merged.TryGetValue(mappedRecipe.ToLowerInvariant(), out desc) && addedNames.Add(desc.Name))
                    {
                        string tag = FormatMatchedRecipeTag(desc);
                        if (!string.IsNullOrEmpty(tag)) results.Add(tag);
                    }
                }

                // 3. RecipeNameAliases match (on proc and title tokens)
                string aliasTarget;
                if (RecipeNameAliases.TryGetValue(proc, out aliasTarget))
                {
                    RecipeDescriptor desc;
                    if (merged.TryGetValue(aliasTarget.ToLowerInvariant(), out desc) && addedNames.Add(desc.Name))
                    {
                        string tag = FormatMatchedRecipeTag(desc);
                        if (!string.IsNullOrEmpty(tag)) results.Add(tag);
                    }
                }
                if (titleLower.Length > 0)
                {
                    string[] titleTokens = Regex.Split(titleLower, "[^a-z0-9_]+");
                    for (int tIdx = 0; tIdx < titleTokens.Length && results.Count < 8; tIdx++)
                    {
                        string tok = titleTokens[tIdx];
                        if (tok.Length < 3) continue;
                        if (RecipeNameAliases.TryGetValue(tok, out aliasTarget))
                        {
                            RecipeDescriptor desc;
                            if (merged.TryGetValue(aliasTarget.ToLowerInvariant(), out desc) && addedNames.Add(desc.Name))
                            {
                                string tag = FormatMatchedRecipeTag(desc);
                                if (!string.IsNullOrEmpty(tag)) results.Add(tag);
                            }
                        }
                    }
                }

                // 4. Universal recipe stem match
                for (int rIdx = 0; rIdx < allDescriptors.Count && results.Count < 8; rIdx++)
                {
                    RecipeDescriptor desc = allDescriptors[rIdx];
                    if (addedNames.Contains(desc.Name)) continue;

                    string stem = desc.Name;
                    string[] suffixes = new string[] { "_live", "_classic", "_pdf", "_gui" };
                    for (int s = 0; s < suffixes.Length; s++)
                    {
                        if (stem.EndsWith(suffixes[s], StringComparison.OrdinalIgnoreCase))
                        {
                            stem = stem.Substring(0, stem.Length - suffixes[s].Length);
                            break;
                        }
                    }

                    bool matched = false;
                    if (stem.Length >= 4 && !GenericTitleMatchStopWords.Contains(stem))
                    {
                        if (string.Equals(proc, stem, StringComparison.OrdinalIgnoreCase))
                        {
                            matched = true;
                        }
                        else if (stem.Length >= 5 && ContainsWordBoundary(titleLower, stem))
                        {
                            matched = true;
                        }
                    }

                    if (!matched && stem.IndexOf('_') >= 0)
                    {
                        string[] parts = stem.Split(new char[] { '_' }, StringSplitOptions.RemoveEmptyEntries);
                        if (parts.Length >= 2)
                        {
                            bool allPresent = true;
                            int sigCount = 0;
                            for (int k = 0; k < parts.Length; k++)
                            {
                                if (parts[k].Length < 3) continue;
                                sigCount++;
                                if (!ContainsWordBoundary(combined, parts[k]))
                                {
                                    allPresent = false;
                                    break;
                                }
                            }
                            if (allPresent && sigCount >= 2)
                            {
                                matched = true;
                            }
                        }
                    }

                    if (matched && addedNames.Add(desc.Name))
                    {
                        string tag = FormatMatchedRecipeTag(desc);
                        if (!string.IsNullOrEmpty(tag)) results.Add(tag);
                    }
                }
            }

            return results;
        }

        private static string ReadUtf8FileCapped(string path, int maxBytes, out bool truncated)
        {
            truncated = false;
            using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                // Leggi al massimo maxBytes + 4 (3 byte eventuale BOM UTF-8 + 1 byte sentinella troncamento)
                byte[] buffer = new byte[maxBytes + 4];
                int totalRead = 0;
                while (totalRead < buffer.Length)
                {
                    int n = fs.Read(buffer, totalRead, buffer.Length - totalRead);
                    if (n <= 0) break;
                    totalRead += n;
                }

                int offset = 0;
                if (totalRead >= 3 && buffer[0] == 0xEF && buffer[1] == 0xBB && buffer[2] == 0xBF)
                {
                    offset = 3;
                }

                int payloadLen = totalRead - offset;
                if (payloadLen <= 0)
                {
                    return "";
                }

                if (payloadLen > maxBytes)
                {
                    truncated = true;
                    int cutLen = maxBytes;
                    while (cutLen > 0 && (buffer[offset + cutLen] & 0xC0) == 0x80)
                    {
                        cutLen--;
                    }
                    return Encoding.UTF8.GetString(buffer, offset, cutLen);
                }

                return Encoding.UTF8.GetString(buffer, offset, payloadLen);
            }
        }

        private bool RunInStaWithTimeout(Action action, int timeoutMs, out Exception capturedException)
        {
            bool dummyAborted;
            return RunInStaWithTimeout(action, timeoutMs, out capturedException, out dummyAborted);
        }

        private bool RunInStaWithTimeout(Action action, int timeoutMs, out Exception capturedException, out bool aborted)
        {
            capturedException = null;
            aborted = false;
            Exception threadEx = null;
            ManualResetEvent doneEvt = new ManualResetEvent(false);

            Thread staThread = new Thread(new ThreadStart(delegate()
            {
                try
                {
                    action();
                }
                catch (Exception ex)
                {
                    threadEx = ex;
                }
                finally
                {
                    try { doneEvt.Set(); } catch { }
                }
            }));
            staThread.IsBackground = true;
            staThread.SetApartmentState(ApartmentState.STA);
            staThread.Start();

            bool completed;
            if (_stopEvent != null)
            {
                int idx = WaitHandle.WaitAny(new WaitHandle[] { doneEvt, _stopEvent }, timeoutMs);
                if (idx == 1)
                {
                    aborted = true;
                    completed = false;
                }
                else
                {
                    completed = (idx == 0);
                }
            }
            else
            {
                completed = doneEvt.WaitOne(timeoutMs);
            }

            if (completed)
            {
                capturedException = threadEx;
                try { doneEvt.Dispose(); } catch { }
            }
            return completed;
        }

        private static void SafeReleaseCom(object obj)
        {
            if (obj == null) return;
            try
            {
                if (Marshal.IsComObject(obj))
                {
                    Marshal.ReleaseComObject(obj);
                }
            }
            catch
            {
            }
        }

        private static object ComGet(object target, string propertyName, params object[] args)
        {
            if (target == null)
            {
                throw new InvalidOperationException("COM target is null for GetProperty '" + propertyName + "'.");
            }
            return target.GetType().InvokeMember(
                propertyName,
                BindingFlags.GetProperty | BindingFlags.OptionalParamBinding,
                null,
                target,
                (args != null && args.Length > 0) ? args : null,
                ComCulture);
        }

        private static object ComGetOrCall(object target, string memberName, params object[] args)
        {
            if (target == null)
            {
                throw new InvalidOperationException("COM target is null for member '" + memberName + "'.");
            }
            return target.GetType().InvokeMember(
                memberName,
                BindingFlags.GetProperty | BindingFlags.InvokeMethod | BindingFlags.OptionalParamBinding,
                null,
                target,
                (args != null && args.Length > 0) ? args : null,
                ComCulture);
        }

        private static void ComSet(object target, string propertyName, object value)
        {
            if (target == null)
            {
                throw new InvalidOperationException("COM target is null for SetProperty '" + propertyName + "'.");
            }
            target.GetType().InvokeMember(
                propertyName,
                BindingFlags.SetProperty | BindingFlags.OptionalParamBinding,
                null,
                target,
                new object[] { value },
                ComCulture);
        }

        private static object ComCall(object target, string methodName, params object[] args)
        {
            if (target == null)
            {
                throw new InvalidOperationException("COM target is null for InvokeMethod '" + methodName + "'.");
            }
            return target.GetType().InvokeMember(
                methodName,
                BindingFlags.InvokeMethod | BindingFlags.OptionalParamBinding,
                null,
                target,
                (args != null && args.Length > 0) ? args : null,
                ComCulture);
        }

        private static string SafeComString(object target, string propertyName)
        {
            if (target == null) return "";
            try
            {
                object v = ComGet(target, propertyName);
                return v != null ? v.ToString() : "";
            }
            catch
            {
                return "";
            }
        }

        private static bool IsMsoTrue(object val)
        {
            if (val == null) return false;
            if (val is bool) return (bool)val;
            try
            {
                return Convert.ToInt32(val, CultureInfo.InvariantCulture) != 0;
            }
            catch
            {
                return false;
            }
        }

        private static object NormalizeCellValue(object v)
        {
            if (v == null || v == DBNull.Value) return null;
            if (v is string || v is bool || v is int || v is long || v is decimal) return v;
            if (v is double)
            {
                double d = (double)v;
                if (double.IsNaN(d) || double.IsInfinity(d)) return null;
                return d;
            }
            if (v is float)
            {
                float f = (float)v;
                if (float.IsNaN(f) || float.IsInfinity(f)) return null;
                return (double)f;
            }
            if (v is DateTime)
            {
                return ((DateTime)v).ToString("o", CultureInfo.InvariantCulture);
            }
            return v.ToString();
        }

        private static object PrepareExcelCellInput(object v)
        {
            if (v == null) return "";
            if (v is string || v is bool || v is int || v is long || v is double || v is float || v is decimal)
            {
                return v;
            }
            return v.ToString();
        }

        private static Exception UnwrapException(Exception ex)
        {
            Exception cur = ex;
            while (cur is TargetInvocationException && cur.InnerException != null)
            {
                cur = cur.InnerException;
            }
            return cur;
        }

        private static string EscapeJsString(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            StringBuilder sb = new StringBuilder(s.Length + 8);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '\\': sb.Append("\\\\"); break;
                    case '"': sb.Append("\\\""); break;
                    case '\'': sb.Append("\\'"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\t': sb.Append("\\t"); break;
                    case '\u2028': sb.Append("\\u2028"); break;
                    case '\u2029': sb.Append("\\u2029"); break;
                    case '\0': break;
                    default: sb.Append(c); break;
                }
            }
            return sb.ToString();
        }

        private static string EscapePowerShellSingleQuoted(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            return s.Replace("'", "''");
        }

        private static bool ContainsForbiddenUrlControlChars(string s)
        {
            if (string.IsNullOrEmpty(s)) return false;
            return s.IndexOfAny(new char[] { '\r', '\n', '\0' }) >= 0;
        }

        private static string CleanPhoneNumber(string phone)
        {
            if (string.IsNullOrEmpty(phone)) return "";
            StringBuilder sb = new StringBuilder(phone.Length);
            for (int i = 0; i < phone.Length; i++)
            {
                char c = phone[i];
                if ((c >= '0' && c <= '9') || (c == '+' && sb.Length == 0))
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        private static string TruncateUtf8(string input, int maxBytes, out bool truncated)
        {
            truncated = false;
            if (string.IsNullOrEmpty(input) || maxBytes <= 0)
            {
                if (!string.IsNullOrEmpty(input)) truncated = true;
                return "";
            }

            byte[] bytes = Encoding.UTF8.GetBytes(input);
            if (bytes.Length <= maxBytes)
            {
                return input;
            }

            truncated = true;
            int len = maxBytes;
            while (len > 0 && (bytes[len] & 0xC0) == 0x80)
            {
                len--;
            }
            return Encoding.UTF8.GetString(bytes, 0, len);
        }

        private static Dictionary<string, object> BuildError(string mode, string errorCode, string error, string recoveryHint)
        {
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = false;
            if (!string.IsNullOrEmpty(mode)) res["mode"] = mode;
            res["error_code"] = errorCode;
            res["error"] = error;
            res["recovery_hint"] = recoveryHint;
            return res;
        }

        private static string GetString(Dictionary<string, object> p, string key, string defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                return p[key].ToString();
            }
            return defaultVal;
        }

        private static int GetInt(Dictionary<string, object> p, string key, int defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                int v;
                if (int.TryParse(p[key].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                {
                    return v;
                }
            }
            return defaultVal;
        }

        private static bool GetBool(Dictionary<string, object> p, string key, bool defaultVal)
        {
            if (p != null && p.ContainsKey(key) && p[key] != null)
            {
                if (p[key] is bool) return (bool)p[key];
                bool b;
                if (bool.TryParse(p[key].ToString(), out b)) return b;
            }
            return defaultVal;
        }

        private static int ClampInt(int val, int min, int max)
        {
            if (val < min) return min;
            if (val > max) return max;
            return val;
        }

        private static ArrayList AsArrayList(object obj)
        {
            if (obj == null) return null;
            if (obj is ArrayList) return (ArrayList)obj;
            if (obj is object[]) return new ArrayList((object[])obj);
            IList list = obj as IList;
            if (list != null) return new ArrayList(list);
            return null;
        }
    }
}
