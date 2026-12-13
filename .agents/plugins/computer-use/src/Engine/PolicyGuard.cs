// ============================================================================
// Engine/PolicyGuard.cs
// Deterministic 3-Tier Anti-Prompt-Injection Policy Guard with Hot-Reload
// & Out-of-Band Confirmation via StopOverlay.exe --confirm
// Compatible with C# 5 / .NET Framework 4.x (csc.exe v4.0.30319, zero ext deps)
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace Antigravity.ComputerUse
{
    public sealed class PolicyDecision
    {
        public bool Allowed;
        public int PolicyTier; // 0 = Deny, 1 = Full, 2 = Guarded
        public string ProcessName;
        public string WindowTitle;
        public string MatchedRule;
        public string Reason;
        public string RecoveryHint;
        public bool UserConfirmed;
        public bool SessionApproved;
    }

    public sealed class PolicyGuard
    {
        private const string TIER0_RECOVERY_HINT = "Finestra protetta (Tier 0: credenziali/password manager/UAC). Operazione vietata dal server.";
        private const string TIER2_DENIED_RECOVERY_HINT = "Azione sensibile negata o scaduta dall'utente nella finestra di conferma. Chiedi istruzioni in chat.";
        private const int DEFAULT_CONFIRM_TIMEOUT_SEC = 45;

        private sealed class PolicyConfig
        {
            public int ConfirmTimeoutSec = DEFAULT_CONFIRM_TIMEOUT_SEC;
            public List<string> Tier0DenyProcesses = new List<string>();
            public List<string> Tier2GuardedProcesses = new List<string>();
            public List<string> Tier2BrowserProcesses = new List<string>();
            public List<string> Tier2BrowserTitleKeywords = new List<string>();
            public List<string> Tier2ActionKeywords = new List<string>();
            public List<string> Tier2DangerousHotkeys = new List<string>();
            public List<string> Tier1NeverBlockKeywords = new List<string>();
        }

        private static readonly HashSet<string> ReadOnlyActionSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "snapshot", "cu_snapshot", "bg_snapshot",
            "list_windows", "cu_list_windows", "bg_list_windows",
            "observe", "cu_observe",
            "screenshot", "cu_screenshot", "bg_screenshot",
            "ocr", "ocr_window", "cu_ocr_window", "bg_ocr_window",
            "find", "cu_find", "bg_find",
            "grid_get", "cu_grid_get", "bg_grid_get",
            "watch", "cu_watch",
            "read_fast", "cu_read_fast",
            "read", "read_value",
            "status", "cu_status", "bg_status",
            "sleep_ms"
        };

        private static readonly HashSet<string> PlainTextTypingActionSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "type", "type_text", "set_value", "set_text", "input_text", "physical_type", "cu_physical_type", "bg_physical_type"
        };

        private static readonly HashSet<string> GlobalDestructiveKeywords = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "elimina definitivamente",
            "svuota cestino",
            "delete permanently"
        };

        private static readonly string[] SafeLeadingVerbs = new string[]
        {
            "annulla",
            "cancel",
            "chiudi",
            "close"
        };

        private readonly object _configLock = new object();
        private readonly object _sessionLock = new object();
        private readonly Func<string> _overlayExePathResolver;
        private readonly HashSet<string> _sessionApprovedProcesses = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        private string _policyFilePath;
        private DateTime _lastWriteUtc = DateTime.MinValue;
        private PolicyConfig _config;
        private bool _policyLoaded = false;
        private string _policySource = "builtin_fallback";

        public bool PolicyLoaded
        {
            get
            {
                lock (_configLock)
                {
                    return _policyLoaded;
                }
            }
        }

        public string PolicySource
        {
            get
            {
                lock (_configLock)
                {
                    return _policySource;
                }
            }
        }

        public string PolicyFilePath
        {
            get
            {
                lock (_configLock)
                {
                    return _policyFilePath;
                }
            }
        }

        public PolicyGuard(string policyFilePath = null, Func<string> overlayExePathResolver = null)
        {
            _overlayExePathResolver = overlayExePathResolver;
            _config = BuildBuiltinDefaultConfig();
            _policyFilePath = !string.IsNullOrEmpty(policyFilePath)
                ? policyFilePath
                : ResolveDefaultPolicyPath();
            ReloadIfChanged();
        }

        public void ClearSessionApprovals()
        {
            lock (_sessionLock)
            {
                _sessionApprovedProcesses.Clear();
            }
        }

        public bool IsSessionApproved(string sessionKey)
        {
            if (string.IsNullOrEmpty(sessionKey)) return false;
            lock (_sessionLock)
            {
                return _sessionApprovedProcesses.Contains(sessionKey);
            }
        }

        public bool ReloadIfChanged()
        {
            lock (_configLock)
            {
                try
                {
                    if (string.IsNullOrEmpty(_policyFilePath))
                    {
                        _policyFilePath = ResolveDefaultPolicyPath();
                    }

                    if (string.IsNullOrEmpty(_policyFilePath) || !File.Exists(_policyFilePath))
                    {
                        if (_policyLoaded)
                        {
                            _config = BuildBuiltinDefaultConfig();
                            _policyLoaded = false;
                            _policySource = "builtin_fallback";
                            _lastWriteUtc = DateTime.MinValue;
                        }
                        return false;
                    }

                    DateTime writeUtc = File.GetLastWriteTimeUtc(_policyFilePath);
                    if (_policyLoaded && writeUtc == _lastWriteUtc)
                    {
                        return false;
                    }

                    string rawJson = File.ReadAllText(_policyFilePath, Encoding.UTF8);
                    PolicyConfig parsed = ParsePolicyJson(rawJson);
                    if (parsed != null)
                    {
                        _config = parsed;
                        _lastWriteUtc = writeUtc;
                        _policyLoaded = true;
                        _policySource = "file";
                        return true;
                    }
                }
                catch
                {
                    // Keep last known good policy (or built-in fallback) on malformed/locked file
                }
                return false;
            }
        }

        public PolicyDecision Evaluate(IntPtr targetHwnd, string actionType, string targetName, string keysOrText)
        {
            ReloadIfChanged();

            string processName = "";
            string windowTitle = "";
            string windowClass = "";

            if (targetHwnd != IntPtr.Zero && NativeMethods.IsWindow(targetHwnd))
            {
                windowTitle = (NativeMethods.GetWindowTitle(targetHwnd) ?? "").Trim();
                windowClass = (NativeMethods.GetWindowClass(targetHwnd) ?? "").Trim();
                processName = ResolveProcessNameFromHwnd(targetHwnd, windowClass, windowTitle);
            }

            return EvaluateCore(processName, windowTitle, actionType, targetName, keysOrText);
        }

        public PolicyDecision EvaluateProcessName(
            string processName,
            string windowTitle,
            string actionType,
            string targetName,
            string keysOrText)
        {
            ReloadIfChanged();
            return EvaluateCore(NormalizeProcessName(processName), windowTitle ?? "", actionType, targetName, keysOrText);
        }

        private PolicyDecision EvaluateCore(
            string normalizedProc,
            string windowTitle,
            string actionType,
            string targetName,
            string keysOrText)
        {
            PolicyConfig cfg;
            lock (_configLock)
            {
                cfg = _config;
            }

            string proc = NormalizeProcessName(normalizedProc);
            string title = (windowTitle ?? "").Trim();
            string act = (actionType ?? "").Trim();
            string target = (targetName ?? "").Trim();
            string input = (keysOrText ?? "").Trim();

            // 1. TIER 0 (DENY): Always block both read and write operations
            if (!string.IsNullOrEmpty(proc) && MatchesProcessList(proc, cfg.Tier0DenyProcesses))
            {
                PolicyDecision deny0 = new PolicyDecision();
                deny0.Allowed = false;
                deny0.PolicyTier = 0;
                deny0.ProcessName = proc;
                deny0.WindowTitle = title;
                deny0.MatchedRule = "tier0_deny_processes:" + proc;
                deny0.Reason = "Protected Tier 0 process '" + proc + "' is blocked by security policy.";
                deny0.RecoveryHint = TIER0_RECOVERY_HINT;
                return deny0;
            }

            // Determine Tier 2 context (guarded process or browser with sensitive title)
            bool isDirectTier2 = !string.IsNullOrEmpty(proc) && MatchesProcessList(proc, cfg.Tier2GuardedProcesses);
            bool isBrowser = !string.IsNullOrEmpty(proc) && MatchesProcessList(proc, cfg.Tier2BrowserProcesses);
            string matchedBrowserKw = isBrowser ? FindMatchingTitleKeyword(title, cfg.Tier2BrowserTitleKeywords) : null;
            bool isTier2Context = isDirectTier2 || !string.IsNullOrEmpty(matchedBrowserKw);

            // 2. READ-ONLY OPERATIONS: Always allowed on Tier 1 and Tier 2
            if (IsReadOnlyAction(act))
            {
                PolicyDecision allowRead = new PolicyDecision();
                allowRead.Allowed = true;
                allowRead.PolicyTier = isTier2Context ? 2 : 1;
                allowRead.ProcessName = proc;
                allowRead.WindowTitle = title;
                return allowRead;
            }

            // 3. Check dangerous hotkeys first (never bypassed by button safe-words)
            string canonicalHotkey = CanonicalizeHotkey(input);
            string matchedTrigger = null;

            if (!string.IsNullOrEmpty(canonicalHotkey))
            {
                for (int i = 0; i < cfg.Tier2DangerousHotkeys.Count; i++)
                {
                    string cfgHk = cfg.Tier2DangerousHotkeys[i];
                    if (string.Equals(canonicalHotkey, cfgHk, StringComparison.OrdinalIgnoreCase))
                    {
                        // ctrl+enter is guarded ONLY inside Tier 2 messaging/mail/sensitive contexts, never elsewhere
                        if (string.Equals(cfgHk, "ctrl+enter", StringComparison.OrdinalIgnoreCase))
                        {
                            if (isTier2Context)
                            {
                                matchedTrigger = "hotkey:" + cfgHk;
                            }
                        }
                        else if (string.Equals(cfgHk, "shift+delete", StringComparison.OrdinalIgnoreCase))
                        {
                            // Permanent delete bypassing Recycle Bin is guarded everywhere
                            matchedTrigger = "hotkey:" + cfgHk;
                        }
                        else if (isTier2Context)
                        {
                            matchedTrigger = "hotkey:" + cfgHk;
                        }
                        break;
                    }
                }
            }

            // 4. If no dangerous hotkey triggered, check Tier 1 never-block safe labels
            if (string.IsNullOrEmpty(matchedTrigger))
            {
                if (IsNeverBlockSafeTarget(target, cfg.Tier1NeverBlockKeywords, cfg.Tier2ActionKeywords))
                {
                    PolicyDecision allowSafe = new PolicyDecision();
                    allowSafe.Allowed = true;
                    allowSafe.PolicyTier = 1;
                    allowSafe.ProcessName = proc;
                    allowSafe.WindowTitle = title;
                    return allowSafe;
                }

                // 5. Check Tier 2 action keywords
                string normalizedTarget = NormalizeForKeywordMatch(target);
                string normalizedAction = NormalizeForKeywordMatch(act);
                bool isPlainTextAction = PlainTextTypingActionSet.Contains(act);
                string normalizedInputForKeywords = isPlainTextAction ? "" : NormalizeForKeywordMatch(input);

                if (isTier2Context)
                {
                    string kw = FindMatchingActionKeyword(normalizedTarget, cfg.Tier2ActionKeywords);
                    if (string.IsNullOrEmpty(kw))
                    {
                        kw = FindMatchingActionKeyword(normalizedAction, cfg.Tier2ActionKeywords);
                    }
                    if (string.IsNullOrEmpty(kw) && !string.IsNullOrEmpty(normalizedInputForKeywords))
                    {
                        kw = FindMatchingActionKeyword(normalizedInputForKeywords, cfg.Tier2ActionKeywords);
                    }
                    if (!string.IsNullOrEmpty(kw))
                    {
                        matchedTrigger = "action_keyword:" + kw;
                    }
                }
                else
                {
                    // In Tier 1 apps (e.g. Explorer), guard only explicit permanent-destruction actions
                    string kw = FindMatchingGlobalDestructiveKeyword(normalizedTarget, cfg.Tier2ActionKeywords);
                    if (!string.IsNullOrEmpty(kw))
                    {
                        matchedTrigger = "destructive_keyword:" + kw;
                    }
                }
            }

            // 6. TIER 1 (FULL): Fast path, no interruption
            if (string.IsNullOrEmpty(matchedTrigger))
            {
                PolicyDecision allowFull = new PolicyDecision();
                allowFull.Allowed = true;
                allowFull.PolicyTier = 1;
                allowFull.ProcessName = proc;
                allowFull.WindowTitle = title;
                return allowFull;
            }

            // 7. TIER 2 TRIGGERED: Check RAM session allowlist
            string sessionKey = BuildSessionKey(proc, isDirectTier2, matchedBrowserKw);
            lock (_sessionLock)
            {
                if (_sessionApprovedProcesses.Contains(sessionKey))
                {
                    PolicyDecision allowSession = new PolicyDecision();
                    allowSession.Allowed = true;
                    allowSession.PolicyTier = 2;
                    allowSession.ProcessName = proc;
                    allowSession.WindowTitle = title;
                    allowSession.MatchedRule = matchedTrigger;
                    allowSession.SessionApproved = true;
                    return allowSession;
                }
            }

            // 8. Out-of-band confirmation modal via StopOverlay.exe --confirm
            string displayApp = BuildDisplayAppLabel(proc, title, matchedBrowserKw);
            string displayAction = !string.IsNullOrEmpty(act) ? act : "action";
            string displayDetail = BuildDisplayDetail(target, input, matchedTrigger);
            int timeoutSec = cfg.ConfirmTimeoutSec > 0 ? cfg.ConfirmTimeoutSec : DEFAULT_CONFIRM_TIMEOUT_SEC;

            int exitCode = PromptUserOutOfBand(displayApp, displayAction, displayDetail, timeoutSec);
            if (exitCode == 0)
            {
                PolicyDecision approvedOnce = new PolicyDecision();
                approvedOnce.Allowed = true;
                approvedOnce.PolicyTier = 2;
                approvedOnce.ProcessName = proc;
                approvedOnce.WindowTitle = title;
                approvedOnce.MatchedRule = matchedTrigger;
                approvedOnce.UserConfirmed = true;
                approvedOnce.SessionApproved = false;
                return approvedOnce;
            }

            if (exitCode == 10)
            {
                lock (_sessionLock)
                {
                    _sessionApprovedProcesses.Add(sessionKey);
                }

                PolicyDecision approvedSession = new PolicyDecision();
                approvedSession.Allowed = true;
                approvedSession.PolicyTier = 2;
                approvedSession.ProcessName = proc;
                approvedSession.WindowTitle = title;
                approvedSession.MatchedRule = matchedTrigger;
                approvedSession.UserConfirmed = true;
                approvedSession.SessionApproved = true;
                return approvedSession;
            }

            PolicyDecision denied = new PolicyDecision();
            denied.Allowed = false;
            denied.PolicyTier = 2;
            denied.ProcessName = proc;
            denied.WindowTitle = title;
            denied.MatchedRule = matchedTrigger;
            denied.Reason = "Tier 2 sensitive action denied or timed out in confirmation dialog (exit_code=" + exitCode.ToString(CultureInfo.InvariantCulture) + ").";
            denied.RecoveryHint = TIER2_DENIED_RECOVERY_HINT;
            return denied;
        }

        private int PromptUserOutOfBand(string appLabel, string actionLabel, string detailLabel, int timeoutSec)
        {
            string overlayExe = ResolveOverlayExecutablePath();
            if (string.IsNullOrEmpty(overlayExe) || !File.Exists(overlayExe))
            {
                return -2;
            }

            int clampedTimeout = timeoutSec;
            if (clampedTimeout < 5) clampedTimeout = 5;
            if (clampedTimeout > 300) clampedTimeout = 300;

            string args = string.Format(
                CultureInfo.InvariantCulture,
                "--confirm --app {0} --action {1} --detail {2} --timeout {3}",
                EscapeCommandLineArg(appLabel, 120),
                EscapeCommandLineArg(actionLabel, 80),
                EscapeCommandLineArg(detailLabel, 240),
                clampedTimeout);

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = overlayExe;
                psi.Arguments = args;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = false;

                using (Process proc = Process.Start(psi))
                {
                    if (proc == null)
                    {
                        return -3;
                    }
                    int waitMs = (clampedTimeout + 5) * 1000;
                    if (!proc.WaitForExit(waitMs))
                    {
                        try { proc.Kill(); } catch { }
                        return 1;
                    }
                    return proc.ExitCode;
                }
            }
            catch
            {
                return -4;
            }
        }

        private string ResolveOverlayExecutablePath()
        {
            if (_overlayExePathResolver != null)
            {
                try
                {
                    string resolved = _overlayExePathResolver();
                    if (!string.IsNullOrEmpty(resolved) && File.Exists(resolved))
                    {
                        return resolved;
                    }
                }
                catch
                {
                }
            }

            try
            {
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string c1 = Path.Combine(baseDir, "StopOverlay.exe");
                if (File.Exists(c1)) return c1;

                string parentBin = Path.GetDirectoryName(baseDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                if (!string.IsNullOrEmpty(parentBin))
                {
                    string c2 = Path.Combine(parentBin, "prebuilt", "StopOverlay.exe");
                    if (File.Exists(c2)) return c2;
                    string c3 = Path.Combine(parentBin, "cache", "StopOverlay.exe");
                    if (File.Exists(c3)) return c3;
                }
            }
            catch
            {
            }

            return null;
        }

        private static string ResolveDefaultPolicyPath()
        {
            try
            {
                string envPath = Environment.GetEnvironmentVariable("COMPUTER_USE_POLICY_PATH");
                if (!string.IsNullOrEmpty(envPath))
                {
                    return envPath;
                }

                string dir = AppDomain.CurrentDomain.BaseDirectory;
                for (int i = 0; i < 6 && !string.IsNullOrEmpty(dir); i++)
                {
                    string candidate = Path.Combine(Path.Combine(dir, "config"), "app_policy.json");
                    if (File.Exists(candidate))
                    {
                        return candidate;
                    }
                    DirectoryInfo parent = Directory.GetParent(dir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                    dir = parent != null ? parent.FullName : null;
                }

                string cwdCandidate = Path.Combine(Path.Combine(Environment.CurrentDirectory, "config"), "app_policy.json");
                if (File.Exists(cwdCandidate))
                {
                    return cwdCandidate;
                }

                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                DirectoryInfo d1 = Directory.GetParent(baseDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                DirectoryInfo d2 = d1 != null ? d1.Parent : null;
                if (d2 != null)
                {
                    return Path.Combine(Path.Combine(d2.FullName, "config"), "app_policy.json");
                }
                return Path.Combine(Path.Combine(baseDir, "config"), "app_policy.json");
            }
            catch
            {
                return "config\\app_policy.json";
            }
        }

        private static string ResolveProcessNameFromHwnd(IntPtr hwnd, string windowClass, string windowTitle)
        {
            uint pid = 0;
            NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
            string procName = QueryNormalizedProcessName(pid);

            // Handle UWP / WinUI apps hosted inside ApplicationFrameHost (e.g. WhatsApp Desktop)
            if (string.Equals(procName, "applicationframehost", StringComparison.OrdinalIgnoreCase))
            {
                string childProc = "";
                NativeMethods.EnumChildWindows(hwnd, delegate(IntPtr childHwnd, IntPtr lParam)
                {
                    uint cPid = 0;
                    NativeMethods.GetWindowThreadProcessId(childHwnd, out cPid);
                    if (cPid != 0 && cPid != pid)
                    {
                        string candidate = QueryNormalizedProcessName(cPid);
                        if (!string.IsNullOrEmpty(candidate) &&
                            !string.Equals(candidate, "applicationframehost", StringComparison.OrdinalIgnoreCase))
                        {
                            childProc = candidate;
                            return false;
                        }
                    }
                    return true;
                }, IntPtr.Zero);

                if (!string.IsNullOrEmpty(childProc))
                {
                    procName = childProc;
                }
            }

            // Fallback for elevated/PPL credential prompts where process query may fail
            if (string.IsNullOrEmpty(procName))
            {
                string clsLower = (windowClass ?? "").ToLowerInvariant();
                string titleLower = (windowTitle ?? "").ToLowerInvariant();
                if (clsLower.IndexOf("credential", StringComparison.Ordinal) >= 0 ||
                    titleLower.IndexOf("windows security", StringComparison.Ordinal) >= 0 ||
                    titleLower.IndexOf("sicurezza di windows", StringComparison.Ordinal) >= 0 ||
                    titleLower.IndexOf("user account control", StringComparison.Ordinal) >= 0 ||
                    titleLower.IndexOf("controllo dell'account utente", StringComparison.Ordinal) >= 0)
                {
                    return "credentialuibroker";
                }
            }

            return procName;
        }

        private static string QueryNormalizedProcessName(uint pid)
        {
            if (pid == 0) return "";
            string exePath = NativeMethods.QueryProcessExePath(pid);
            if (!string.IsNullOrEmpty(exePath))
            {
                return NormalizeProcessName(Path.GetFileName(exePath));
            }
            try
            {
                using (Process p = Process.GetProcessById((int)pid))
                {
                    return NormalizeProcessName(p.ProcessName);
                }
            }
            catch
            {
                return "";
            }
        }

        private static string NormalizeProcessName(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string s = raw.Trim().ToLowerInvariant();
            int slash = s.LastIndexOf('\\');
            if (slash >= 0 && slash + 1 < s.Length)
            {
                s = s.Substring(slash + 1);
            }
            int fslash = s.LastIndexOf('/');
            if (fslash >= 0 && fslash + 1 < s.Length)
            {
                s = s.Substring(fslash + 1);
            }
            if (s.EndsWith(".exe", StringComparison.Ordinal))
            {
                s = s.Substring(0, s.Length - 4);
            }
            return s.Trim();
        }

        private static bool MatchesProcessList(string normalizedProc, List<string> list)
        {
            if (string.IsNullOrEmpty(normalizedProc) || list == null) return false;
            for (int i = 0; i < list.Count; i++)
            {
                string entry = list[i];
                if (string.IsNullOrEmpty(entry)) continue;
                if (string.Equals(normalizedProc, entry, StringComparison.Ordinal))
                {
                    return true;
                }
                if (normalizedProc.Length > entry.Length &&
                    normalizedProc.StartsWith(entry, StringComparison.Ordinal))
                {
                    char sep = normalizedProc[entry.Length];
                    if (sep == '.' || sep == '-' || sep == '_' || sep == ' ')
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private static bool IsReadOnlyAction(string actionType)
        {
            if (string.IsNullOrEmpty(actionType)) return false;
            return ReadOnlyActionSet.Contains(actionType.Trim());
        }

        private static string CanonicalizeHotkey(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string s = raw.Trim().ToLowerInvariant();
            if (s.Length == 0 || s.Length > 64) return "";

            // Handle SendKeys shorthand (e.g. ^{enter}, +{delete}, +{del})
            if (s.IndexOf('{') >= 0 && (s[0] == '^' || s[0] == '+' || s[0] == '%'))
            {
                bool skCtrl = false;
                bool skAlt = false;
                bool skShift = false;
                int idx = 0;
                while (idx < s.Length && (s[idx] == '^' || s[idx] == '+' || s[idx] == '%'))
                {
                    if (s[idx] == '^') skCtrl = true;
                    else if (s[idx] == '+') skShift = true;
                    else if (s[idx] == '%') skAlt = true;
                    idx++;
                }
                string remainder = s.Substring(idx).Trim().Trim('{', '}').Trim();
                string normMain = NormalizeKeyToken(remainder);
                if (!string.IsNullOrEmpty(normMain) && (skCtrl || skAlt || skShift))
                {
                    return AssembleCanonicalHotkey(skCtrl, skAlt, skShift, false, normMain);
                }
            }

            if (s.IndexOf('+') < 0)
            {
                return "";
            }

            string[] parts = s.Split(new char[] { '+' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 2) return "";

            bool hasCtrl = false;
            bool hasAlt = false;
            bool hasShift = false;
            bool hasWin = false;
            string mainKey = "";

            for (int i = 0; i < parts.Length; i++)
            {
                string tok = parts[i].Trim().Trim('{', '}').Trim();
                if (tok.Length == 0) continue;

                if (tok == "ctrl" || tok == "control" || tok == "lctrl" || tok == "rctrl" || tok == "lcontrol" || tok == "rcontrol")
                {
                    hasCtrl = true;
                }
                else if (tok == "alt" || tok == "menu" || tok == "lalt" || tok == "ralt" || tok == "lmenu" || tok == "rmenu")
                {
                    hasAlt = true;
                }
                else if (tok == "shift" || tok == "lshift" || tok == "rshift")
                {
                    hasShift = true;
                }
                else if (tok == "win" || tok == "lwin" || tok == "rwin" || tok == "meta" || tok == "super" || tok == "cmd")
                {
                    hasWin = true;
                }
                else
                {
                    if (!string.IsNullOrEmpty(mainKey))
                    {
                        // More than one non-modifier token -> not a standard hotkey combo
                        return "";
                    }
                    mainKey = NormalizeKeyToken(tok);
                }
            }

            if (!(hasCtrl || hasAlt || hasShift || hasWin) || string.IsNullOrEmpty(mainKey))
            {
                return "";
            }

            return AssembleCanonicalHotkey(hasCtrl, hasAlt, hasShift, hasWin, mainKey);
        }

        private static string NormalizeKeyToken(string tok)
        {
            if (string.IsNullOrEmpty(tok)) return "";
            string t = tok.Trim().ToLowerInvariant();
            if (t == "return" || t == "kp_enter" || t == "vk_return") return "enter";
            if (t == "del" || t == "vk_delete") return "delete";
            if (t == "esc" || t == "vk_escape") return "escape";
            if (t == "bs" || t == "back" || t == "vk_back") return "backspace";
            return t;
        }

        private static string AssembleCanonicalHotkey(bool ctrl, bool alt, bool shift, bool win, string mainKey)
        {
            List<string> parts = new List<string>(5);
            if (ctrl) parts.Add("ctrl");
            if (alt) parts.Add("alt");
            if (shift) parts.Add("shift");
            if (win) parts.Add("win");
            parts.Add(mainKey);
            return string.Join("+", parts.ToArray());
        }

        private static string NormalizeForKeywordMatch(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            // Split CamelCase (e.g. "SendMessageButton" -> "Send Message Button") before lowercasing
            string split = Regex.Replace(raw, "([a-z0-9])([A-Z])", "$1 $2");
            split = split.ToLowerInvariant();
            split = split.Replace('&', ' ');
            split = split.Replace('_', ' ');
            split = split.Replace('-', ' ');
            split = split.Replace('/', ' ');
            split = split.Replace('.', ' ');
            split = Regex.Replace(split, "\\s+", " ").Trim();
            return split;
        }

        private static string StripShortcutAnnotations(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string s = raw.Replace("&", "").Trim();
            s = Regex.Replace(s, "\\s*\\([^)]*\\)\\s*$", "").Trim();
            s = Regex.Replace(s, "\\s+", " ").ToLowerInvariant();
            return s;
        }

        private static bool IsNeverBlockSafeTarget(string targetName, List<string> safeKeywords, List<string> dangerousKeywords)
        {
            if (string.IsNullOrEmpty(targetName) || safeKeywords == null || safeKeywords.Count == 0)
            {
                return false;
            }

            string clean = StripShortcutAnnotations(targetName);
            if (clean.Length == 0) return false;

            // Exact match against safe labels (e.g. "Salva", "OK", "Applica", "Annulla", "Chiudi")
            for (int i = 0; i < safeKeywords.Count; i++)
            {
                string kw = safeKeywords[i];
                if (!string.IsNullOrEmpty(kw) && string.Equals(clean, kw, StringComparison.Ordinal))
                {
                    return true;
                }
            }

            // Safe leading cancel/close verbs (e.g. "Annulla invio", "Cancel send", "Chiudi finestra")
            for (int i = 0; i < SafeLeadingVerbs.Length; i++)
            {
                string verb = SafeLeadingVerbs[i];
                if (clean.StartsWith(verb + " ", StringComparison.Ordinal))
                {
                    return true;
                }
            }

            // Safe label with non-dangerous suffix (e.g. "Salva bozza", "Save draft"), never bypassing prompt-injected dangerous terms
            string normTarget = NormalizeForKeywordMatch(targetName);
            bool hasDanger = !string.IsNullOrEmpty(FindMatchingActionKeyword(normTarget, dangerousKeywords));
            if (hasDanger)
            {
                return false;
            }

            for (int i = 0; i < safeKeywords.Count; i++)
            {
                string kw = safeKeywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                if (MatchesWordBoundary(normTarget, kw))
                {
                    return true;
                }
            }

            return false;
        }

        private static bool MatchesWordBoundary(string normalizedText, string keywordLower)
        {
            if (string.IsNullOrEmpty(normalizedText) || string.IsNullOrEmpty(keywordLower))
            {
                return false;
            }
            string pattern = "(?<![a-z0-9])" + Regex.Escape(keywordLower) + "(?![a-z0-9])";
            return Regex.IsMatch(normalizedText, pattern, RegexOptions.CultureInvariant);
        }

        private static string FindMatchingActionKeyword(string normalizedText, List<string> keywords)
        {
            if (string.IsNullOrEmpty(normalizedText) || keywords == null) return null;
            for (int i = 0; i < keywords.Count; i++)
            {
                string kw = keywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                if (MatchesWordBoundary(normalizedText, kw))
                {
                    return kw;
                }
            }
            return null;
        }

        private static string FindMatchingGlobalDestructiveKeyword(string normalizedText, List<string> keywords)
        {
            if (string.IsNullOrEmpty(normalizedText) || keywords == null) return null;
            for (int i = 0; i < keywords.Count; i++)
            {
                string kw = keywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                if (GlobalDestructiveKeywords.Contains(kw) && MatchesWordBoundary(normalizedText, kw))
                {
                    return kw;
                }
            }
            return null;
        }

        private static string FindMatchingTitleKeyword(string windowTitle, List<string> titleKeywords)
        {
            if (string.IsNullOrEmpty(windowTitle) || titleKeywords == null) return null;
            string titleLower = windowTitle.ToLowerInvariant();
            string normTitle = NormalizeForKeywordMatch(windowTitle);

            for (int i = 0; i < titleKeywords.Count; i++)
            {
                string kw = titleKeywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                // Short keywords (e.g. "pec", "f24") require word boundary to avoid matching "inspect"/"spec"
                if (kw.Length <= 3)
                {
                    if (MatchesWordBoundary(normTitle, kw))
                    {
                        return kw;
                    }
                }
                else
                {
                    if (titleLower.IndexOf(kw, StringComparison.Ordinal) >= 0)
                    {
                        return kw;
                    }
                }
            }
            return null;
        }

        private static string BuildSessionKey(string proc, bool isDirectTier2, string matchedBrowserKw)
        {
            string p = string.IsNullOrEmpty(proc) ? "desktop" : proc;
            if (!isDirectTier2 && !string.IsNullOrEmpty(matchedBrowserKw))
            {
                return "browser:" + p + ":" + matchedBrowserKw;
            }
            return "app:" + p;
        }

        private static string BuildDisplayAppLabel(string proc, string title, string matchedBrowserKw)
        {
            string app = string.IsNullOrEmpty(proc) ? "desktop" : proc;
            if (!string.IsNullOrEmpty(matchedBrowserKw))
            {
                app = app + " [" + matchedBrowserKw + "]";
            }
            if (!string.IsNullOrEmpty(title))
            {
                string shortTitle = title.Length > 60 ? title.Substring(0, 60) + "..." : title;
                return app + " - " + shortTitle;
            }
            return app;
        }

        private static string BuildDisplayDetail(string target, string input, string matchedTrigger)
        {
            List<string> parts = new List<string>(3);
            if (!string.IsNullOrEmpty(target))
            {
                parts.Add("Target: " + target);
            }
            if (!string.IsNullOrEmpty(input))
            {
                parts.Add("Input: " + input);
            }
            if (!string.IsNullOrEmpty(matchedTrigger))
            {
                parts.Add("Regola: " + matchedTrigger);
            }
            if (parts.Count == 0)
            {
                return "Azione sensibile rilevata";
            }
            return string.Join(" | ", parts.ToArray());
        }

        private static string EscapeCommandLineArg(string value, int maxLen)
        {
            string clean = (value ?? "").Replace("\r\n", " ").Replace('\r', ' ').Replace('\n', ' ').Replace('\t', ' ').Trim();
            if (maxLen > 0 && clean.Length > maxLen)
            {
                clean = clean.Substring(0, maxLen) + "...";
            }
            if (clean.Length == 0)
            {
                return "\"\"";
            }

            StringBuilder sb = new StringBuilder(clean.Length + 8);
            sb.Append('"');
            int backslashes = 0;
            for (int i = 0; i < clean.Length; i++)
            {
                char ch = clean[i];
                if (ch == '\\')
                {
                    backslashes++;
                }
                else if (ch == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(ch);
                }
            }
            if (backslashes > 0)
            {
                sb.Append('\\', backslashes * 2);
            }
            sb.Append('"');
            return sb.ToString();
        }

        private static PolicyConfig ParsePolicyJson(string rawJson)
        {
            if (string.IsNullOrEmpty(rawJson)) return null;
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            Dictionary<string, object> root = serializer.Deserialize<Dictionary<string, object>>(rawJson);
            if (root == null) return null;

            PolicyConfig fallback = BuildBuiltinDefaultConfig();
            PolicyConfig cfg = new PolicyConfig();

            cfg.ConfirmTimeoutSec = ReadIntOrDefault(root, "confirm_timeout_sec", fallback.ConfirmTimeoutSec);
            if (cfg.ConfirmTimeoutSec < 5) cfg.ConfirmTimeoutSec = 5;
            if (cfg.ConfirmTimeoutSec > 300) cfg.ConfirmTimeoutSec = 300;

            cfg.Tier0DenyProcesses = ReadNormalizedProcessList(root, "tier0_deny_processes", fallback.Tier0DenyProcesses);
            cfg.Tier2GuardedProcesses = ReadNormalizedProcessList(root, "tier2_guarded_processes", fallback.Tier2GuardedProcesses);
            cfg.Tier2BrowserProcesses = ReadNormalizedProcessList(root, "tier2_browser_processes", fallback.Tier2BrowserProcesses);
            cfg.Tier2BrowserTitleKeywords = ReadLowerStringList(root, "tier2_browser_title_keywords", fallback.Tier2BrowserTitleKeywords);
            cfg.Tier2ActionKeywords = ReadLowerStringList(root, "tier2_action_keywords", fallback.Tier2ActionKeywords);
            cfg.Tier2DangerousHotkeys = ReadCanonicalHotkeyList(root, "tier2_dangerous_hotkeys", fallback.Tier2DangerousHotkeys);
            cfg.Tier1NeverBlockKeywords = ReadLowerStringList(root, "tier1_never_block_keywords", fallback.Tier1NeverBlockKeywords);
            return cfg;
        }

        private static int ReadIntOrDefault(Dictionary<string, object> root, string key, int defaultValue)
        {
            if (root == null || !root.ContainsKey(key) || root[key] == null) return defaultValue;
            int val;
            if (int.TryParse(root[key].ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out val))
            {
                return val;
            }
            return defaultValue;
        }

        private static List<string> ReadLowerStringList(Dictionary<string, object> root, string key, List<string> fallback)
        {
            if (root == null || !root.ContainsKey(key) || root[key] == null)
            {
                return new List<string>(fallback);
            }
            IEnumerable items = root[key] as IEnumerable;
            if (items == null || root[key] is string)
            {
                return new List<string>(fallback);
            }
            List<string> list = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (object item in items)
            {
                if (item == null) continue;
                string s = Regex.Replace(item.ToString().Trim().ToLowerInvariant(), "\\s+", " ");
                if (s.Length > 0 && seen.Add(s))
                {
                    list.Add(s);
                }
            }
            return list;
        }

        private static List<string> ReadNormalizedProcessList(Dictionary<string, object> root, string key, List<string> fallback)
        {
            if (root == null || !root.ContainsKey(key) || root[key] == null)
            {
                return new List<string>(fallback);
            }
            IEnumerable items = root[key] as IEnumerable;
            if (items == null || root[key] is string)
            {
                return new List<string>(fallback);
            }
            List<string> list = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (object item in items)
            {
                if (item == null) continue;
                string p = NormalizeProcessName(item.ToString());
                if (p.Length > 0 && seen.Add(p))
                {
                    list.Add(p);
                }
            }
            return list;
        }

        private static List<string> ReadCanonicalHotkeyList(Dictionary<string, object> root, string key, List<string> fallback)
        {
            if (root == null || !root.ContainsKey(key) || root[key] == null)
            {
                return new List<string>(fallback);
            }
            IEnumerable items = root[key] as IEnumerable;
            if (items == null || root[key] is string)
            {
                return new List<string>(fallback);
            }
            List<string> list = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (object item in items)
            {
                if (item == null) continue;
                string hk = CanonicalizeHotkey(item.ToString());
                if (hk.Length > 0 && seen.Add(hk))
                {
                    list.Add(hk);
                }
            }
            return list;
        }

        private static PolicyConfig BuildBuiltinDefaultConfig()
        {
            PolicyConfig cfg = new PolicyConfig();
            cfg.ConfirmTimeoutSec = DEFAULT_CONFIRM_TIMEOUT_SEC;

            cfg.Tier0DenyProcesses = new List<string>(new string[]
            {
                "keepass", "keepassxc", "1password", "bitwarden", "dashlane",
                "lastpass", "enpass", "roboform", "nordpass",
                "credentialuibroker", "consent"
            });

            cfg.Tier2GuardedProcesses = new List<string>(new string[]
            {
                "whatsapp", "telegram", "thunderbird", "olk", "outlook"
            });

            cfg.Tier2BrowserProcesses = new List<string>(new string[]
            {
                "chrome", "msedge", "firefox", "brave"
            });

            cfg.Tier2BrowserTitleKeywords = new List<string>(new string[]
            {
                "whatsapp", "telegram", "webmail", "pec", "aruba", "legalmail",
                "gmail", "outlook", "banca", "banking", "unicredit", "intesa",
                "fineco", "bonifico", "f24", "agenzia delle entrate", "poste italiane"
            });

            cfg.Tier2ActionKeywords = new List<string>(new string[]
            {
                "invia", "send", "paga", "pay", "bonifico", "autorizza",
                "conferma pagamento", "trasmetti", "invia sdi",
                "elimina definitivamente", "svuota cestino", "delete permanently"
            });

            cfg.Tier2DangerousHotkeys = new List<string>(new string[]
            {
                "shift+delete", "ctrl+enter"
            });

            cfg.Tier1NeverBlockKeywords = new List<string>(new string[]
            {
                "salva", "save", "salva con nome", "ok", "applica",
                "annulla", "cancel", "chiudi", "close"
            });

            return cfg;
        }
    }
}
