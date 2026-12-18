// ============================================================================
// Module 18/19: Scripting/ScriptDirectiveEngine.cs
// OPT-1 (@cu-include + Whitelist + Anti-Recursion + SourceMap)
// OPT-2 (@cu-step Fail-Fast, zero pause_ms)
// OPT-3 (Contextual Error Diagnostics & Recovery Hints)
// OPT-6 (Inline verify_summary via System.Drawing, <15ms, zero file lock)
// Pure C# 5 / .NET Framework 4.0 x64 - Zero External Dependencies
// ============================================================================
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

namespace Antigravity.ComputerUse
{
    internal sealed class SourceMapEntry
    {
        public int MergedLine;
        public string SourceName;
        public int OriginalLine;
        public string LineText;
    }

    internal sealed class ScriptSourceMap
    {
        public readonly List<SourceMapEntry> Entries = new List<SourceMapEntry>();
        public readonly Dictionary<string, string[]> FileLinesBySource =
            new Dictionary<string, string[]>(StringComparer.OrdinalIgnoreCase);

        public void RegisterSourceLines(string sourceName, string[] lines)
        {
            if (string.IsNullOrEmpty(sourceName) || lines == null) return;
            if (!FileLinesBySource.ContainsKey(sourceName))
            {
                FileLinesBySource[sourceName] = lines;
            }
        }

        public void AddEntry(string sourceName, int originalLine, string lineText)
        {
            SourceMapEntry entry = new SourceMapEntry();
            entry.MergedLine = Entries.Count + 1;
            entry.SourceName = sourceName ?? "<inline>";
            entry.OriginalLine = originalLine;
            entry.LineText = lineText ?? "";
            Entries.Add(entry);
        }
    }

    internal sealed class ScriptDirectiveExpansionResult
    {
        public bool Ok;
        public string ExpandedCode;
        public ScriptSourceMap SourceMap;
        public readonly List<string> IncludedFiles = new List<string>();
        public string ErrorCode;
        public string ErrorMessage;
        public string RecoveryHint;
    }

    internal sealed class ScriptStepSegment
    {
        public int Index;
        public string Label;
        public string Code;
        public ScriptSourceMap SourceMap;
    }

    internal sealed class ScriptStepSplitResult
    {
        public bool HasSteps;
        public readonly List<ScriptStepSegment> Steps = new List<ScriptStepSegment>();
    }

    internal sealed partial class WorkerEngine
    {
        internal const int ScriptMaxIncludeDepth = 3;
        internal const int ScriptMaxMergedBytes = 262144; // 256 KB
        private const int MaxVisualFingerprintKeys = 32;
        private const int VisualThumbDim = 64;
        private const int VisualThumbPixels = VisualThumbDim * VisualThumbDim; // 4096
        private const int VisualThumbBytes = VisualThumbPixels * 3; // 12288

        private static readonly Regex JsxIncludeDirectiveRegex = new Regex(
            @"^\s*//\s*@cu-include\s+(.+?)\s*$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly Regex PsIncludeDirectiveRegex = new Regex(
            @"^\s*#\s*@cu-include\s+(.+?)\s*$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly Regex JsxStepDirectiveRegex = new Regex(
            @"^\s*//\s*@cu-step\s+(.+?)\s*$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly Regex PsStepDirectiveRegex = new Regex(
            @"^\s*#\s*@cu-step\s+(.+?)\s*$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly Regex StepPauseStripRegex = new Regex(
            @"(?:[\s,;|]+)?pause_ms\s*[:=]\s*\d+",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly Regex ReportedLineRegex = new Regex(
            @"(?:\bline\s*[: ]+|\briga\s*[: ]+)(\d+)",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

        private static readonly HashSet<string> AllowedIncludeExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".ps1", ".jsx", ".js", ".txt"
        };

        private static readonly HashSet<string> AllowedComEvalFileExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".ps1", ".psm1", ".txt"
        };

        private static readonly HashSet<string> AllowedAdobeJsxFileExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".jsx", ".js", ".txt"
        };

        private static readonly HashSet<string> ForbiddenSensitiveExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".env", ".key", ".enc", ".pem", ".pfx", ".p12", ".crt", ".cer", ".der", ".kdbx", ".credentials"
        };

        private static readonly object _visualFingerprintLock = new object();
        private static readonly Dictionary<string, byte[]> _lastVisualFingerprintByKey =
            new Dictionary<string, byte[]>(StringComparer.OrdinalIgnoreCase);
        private static readonly List<string> _visualFingerprintLruOrder = new List<string>();

        // ====================================================================
        // OPT-1: Plugin Root & Whitelist Path Resolution
        // ====================================================================
        internal static string ResolvePluginRootDirectory()
        {
            string envRoot = Environment.GetEnvironmentVariable("CU_PLUGIN_ROOT");
            if (!string.IsNullOrWhiteSpace(envRoot))
            {
                try
                {
                    string cleanEnv = Path.GetFullPath(envRoot.Trim().Trim('"'));
                    if (Directory.Exists(cleanEnv))
                    {
                        return cleanEnv;
                    }
                }
                catch
                {
                }
            }

            string found = SearchPluginRootUpwards(AppDomain.CurrentDomain.BaseDirectory, 4);
            if (!string.IsNullOrEmpty(found)) return found;

            found = SearchPluginRootUpwards(Environment.CurrentDirectory, 3);
            if (!string.IsNullOrEmpty(found)) return found;

            return null;
        }

        private static string SearchPluginRootUpwards(string startDir, int maxParentLevels)
        {
            if (string.IsNullOrEmpty(startDir)) return null;
            try
            {
                DirectoryInfo dir = new DirectoryInfo(startDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                for (int level = 0; level <= maxParentLevels && dir != null; level++)
                {
                    string recipesDir = Path.Combine(dir.FullName, "recipes");
                    string pluginJson = Path.Combine(dir.FullName, "plugin.json");
                    if (Directory.Exists(recipesDir) || File.Exists(pluginJson))
                    {
                        return dir.FullName;
                    }
                    dir = dir.Parent;
                }
            }
            catch
            {
            }
            return null;
        }

        private static string NormalizeDirPrefix(string dirPath)
        {
            if (string.IsNullOrEmpty(dirPath)) return "";
            try
            {
                string full = Path.GetFullPath(dirPath.Trim().Trim('"'));
                if (!full.EndsWith("\\", StringComparison.Ordinal))
                {
                    full += "\\";
                }
                return full;
            }
            catch
            {
                return "";
            }
        }

        private static bool IsPathInsideDirectory(string fullFilePath, string normalizedDirPrefix)
        {
            if (string.IsNullOrEmpty(fullFilePath) || string.IsNullOrEmpty(normalizedDirPrefix)) return false;
            return fullFilePath.StartsWith(normalizedDirPrefix, StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsForbiddenSensitiveOrSystemPath(string fullPath)
        {
            if (string.IsNullOrEmpty(fullPath)) return true;

            string canonicalPath;
            try
            {
                canonicalPath = Path.GetFullPath(fullPath);
            }
            catch
            {
                return true;
            }

            // Block .gemini\config anywhere, EXCEPT strictly inside canonical <pluginRoot>\recipes\
            string lower = canonicalPath.ToLowerInvariant().Replace('/', '\\');
            if (lower.IndexOf("\\.gemini\\config\\", StringComparison.Ordinal) >= 0 ||
                lower.EndsWith("\\.gemini\\config", StringComparison.Ordinal))
            {
                bool isInsidePluginRecipes = false;
                string pluginRoot = ResolvePluginRootDirectory();
                if (!string.IsNullOrEmpty(pluginRoot))
                {
                    string recipesPrefix = NormalizeDirPrefix(Path.Combine(pluginRoot, "recipes"));
                    if (recipesPrefix.Length > 0 && IsPathInsideDirectory(canonicalPath, recipesPrefix))
                    {
                        isInsidePluginRecipes = true;
                    }
                }
                if (!isInsidePluginRecipes)
                {
                    return true;
                }
            }

            // Block Windows, Program Files, ProgramData
            string winDir = NormalizeDirPrefix(Environment.GetFolderPath(Environment.SpecialFolder.Windows));
            if (winDir.Length == 0) winDir = "C:\\Windows\\";
            if (IsPathInsideDirectory(canonicalPath, winDir)) return true;

            string pf = NormalizeDirPrefix(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles));
            if (pf.Length > 0 && IsPathInsideDirectory(canonicalPath, pf)) return true;

            string pf86 = NormalizeDirPrefix(Environment.GetEnvironmentVariable("ProgramFiles(x86)"));
            if (pf86.Length > 0 && IsPathInsideDirectory(canonicalPath, pf86)) return true;

            string progData = NormalizeDirPrefix(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData));
            if (progData.Length > 0 && IsPathInsideDirectory(canonicalPath, progData)) return true;

            // Block sensitive filenames / extensions
            string fileName = Path.GetFileName(canonicalPath) ?? "";
            string fileNameLower = fileName.ToLowerInvariant();
            if (fileNameLower == ".env" ||
                fileNameLower.StartsWith(".env.", StringComparison.Ordinal) ||
                fileNameLower == "secrets.enc" ||
                fileNameLower == "secrets.json" ||
                fileNameLower.EndsWith(".env", StringComparison.Ordinal))
            {
                return true;
            }

            string ext = Path.GetExtension(canonicalPath) ?? "";
            if (ForbiddenSensitiveExtensions.Contains(ext))
            {
                return true;
            }

            return false;
        }

        private static bool IsPathInAllowedWhitelistRoots(string fullPath)
        {
            if (string.IsNullOrEmpty(fullPath)) return false;

            // 1. <plugin_root>\recipes\
            string pluginRoot = ResolvePluginRootDirectory();
            if (!string.IsNullOrEmpty(pluginRoot))
            {
                string recipesPrefix = NormalizeDirPrefix(Path.Combine(pluginRoot, "recipes"));
                if (IsPathInsideDirectory(fullPath, recipesPrefix))
                {
                    return true;
                }
            }

            // 2. System/User Temp directory
            string tempPrefix = NormalizeDirPrefix(Path.GetTempPath());
            if (IsPathInsideDirectory(fullPath, tempPrefix))
            {
                return true;
            }

            // 3. Antigravity scratch directory: %USERPROFILE%\.gemini\antigravity\brain\<conv>\scratch\
            string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(userProfile))
            {
                string brainPrefix = NormalizeDirPrefix(Path.Combine(Path.Combine(Path.Combine(userProfile, ".gemini"), "antigravity"), "brain"));
                if (IsPathInsideDirectory(fullPath, brainPrefix))
                {
                    string relFromBrain = fullPath.Substring(brainPrefix.Length);
                    if (relFromBrain.IndexOf("\\scratch\\", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return true;
                    }
                }
            }

            // 4. Current workspace (excluding drive root) & BACKOFFICE_USER_DIR
            string cwd = NormalizeDirPrefix(Environment.CurrentDirectory);
            if (cwd.Length > 4 && IsPathInsideDirectory(fullPath, cwd))
            {
                return true;
            }

            string envUserDir = Environment.GetEnvironmentVariable("BACKOFFICE_USER_DIR");
            if (!string.IsNullOrWhiteSpace(envUserDir))
            {
                string userPrefix = NormalizeDirPrefix(envUserDir);
                if (userPrefix.Length > 4 && IsPathInsideDirectory(fullPath, userPrefix))
                {
                    return true;
                }
            }

            return false;
        }

        internal static bool TryResolveAllowedScriptPath(
            string rawPath,
            string baseScriptDir,
            bool isInclude,
            out string resolvedFullPath,
            out string errorCode,
            out string errorMessage,
            bool isJsx = false)
        {
            resolvedFullPath = null;
            errorCode = null;
            errorMessage = null;

            string deniedCode = isInclude ? "INCLUDE_PATH_DENIED" : "FILE_PATH_DENIED";
            string notFoundCode = isInclude ? "INCLUDE_NOT_FOUND" : "FILE_NOT_FOUND";

            if (string.IsNullOrWhiteSpace(rawPath))
            {
                errorCode = deniedCode;
                errorMessage = "Empty script path.";
                return false;
            }

            string clean = rawPath.Trim();
            if ((clean.StartsWith("\"", StringComparison.Ordinal) && clean.EndsWith("\"", StringComparison.Ordinal) && clean.Length >= 2) ||
                (clean.StartsWith("'", StringComparison.Ordinal) && clean.EndsWith("'", StringComparison.Ordinal) && clean.Length >= 2))
            {
                clean = clean.Substring(1, clean.Length - 2).Trim();
            }

            if (clean.Length == 0 || clean.IndexOfAny(new char[] { '\r', '\n', '\0' }) >= 0)
            {
                errorCode = deniedCode;
                errorMessage = "Invalid characters in path: '" + rawPath + "'.";
                return false;
            }

            string normalizedInput = clean.Replace('/', '\\');
            List<string> candidates = new List<string>();
            try
            {
                if (Path.IsPathRooted(normalizedInput))
                {
                    candidates.Add(Path.GetFullPath(normalizedInput));
                }
                else
                {
                    if (!string.IsNullOrEmpty(baseScriptDir))
                    {
                        candidates.Add(Path.GetFullPath(Path.Combine(baseScriptDir, normalizedInput)));
                    }
                    string pluginRoot = ResolvePluginRootDirectory();
                    if (!string.IsNullOrEmpty(pluginRoot))
                    {
                        candidates.Add(Path.GetFullPath(Path.Combine(pluginRoot, normalizedInput)));
                    }
                    candidates.Add(Path.GetFullPath(Path.Combine(Environment.CurrentDirectory, normalizedInput)));
                }
            }
            catch (Exception ex)
            {
                errorCode = deniedCode;
                errorMessage = "Invalid path syntax '" + clean + "': " + ex.Message;
                return false;
            }

            // Pick first existing candidate; if none exists, evaluate first candidate so whitelist denial runs before not-found.
            string chosen = null;
            for (int i = 0; i < candidates.Count; i++)
            {
                if (File.Exists(candidates[i]))
                {
                    chosen = candidates[i];
                    break;
                }
            }
            if (chosen == null && candidates.Count > 0)
            {
                chosen = candidates[0];
            }

            if (string.IsNullOrEmpty(chosen))
            {
                errorCode = deniedCode;
                errorMessage = "Unable to resolve path: '" + clean + "'.";
                return false;
            }

            if (IsForbiddenSensitiveOrSystemPath(chosen))
            {
                errorCode = deniedCode;
                errorMessage = "Path denied by security policy: '" + clean + "'.";
                return false;
            }

            string ext = Path.GetExtension(chosen) ?? "";
            HashSet<string> allowedExts = isInclude
                ? AllowedIncludeExtensions
                : (isJsx ? AllowedAdobeJsxFileExtensions : AllowedComEvalFileExtensions);
            if (!allowedExts.Contains(ext))
            {
                errorCode = deniedCode;
                errorMessage = "File extension '" + ext + "' is not allowed for " + (isInclude ? "@cu-include" : "file_path") + ".";
                return false;
            }

            if (!IsPathInAllowedWhitelistRoots(chosen))
            {
                errorCode = deniedCode;
                errorMessage = "Path '" + clean + "' is outside allowed whitelist roots (plugin recipes/, Temp, Antigravity brain scratch/, or active workspace).";
                return false;
            }

            if (!File.Exists(chosen))
            {
                errorCode = notFoundCode;
                errorMessage = "Script file not found: '" + clean + "' (resolved: " + chosen + ").";
                return false;
            }

            resolvedFullPath = chosen;
            return true;
        }

        // ====================================================================
        // OPT-1: Recursive @cu-include Expansion + Exact Source Map
        // ====================================================================
        internal static string[] SplitLinesPreservingNumbers(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return new string[0];
            }
            string normalized = text.Replace("\r\n", "\n").Replace('\r', '\n');
            return normalized.Split('\n');
        }

        internal static ScriptDirectiveExpansionResult ExpandScriptDirectives(
            string rawCode,
            string rootSourceName,
            string rootBaseDir,
            bool isJsx)
        {
            ScriptDirectiveExpansionResult res = new ScriptDirectiveExpansionResult();
            res.SourceMap = new ScriptSourceMap();

            string safeRootName = string.IsNullOrEmpty(rootSourceName) ? "<inline>" : rootSourceName;
            string[] rootLines = SplitLinesPreservingNumbers(rawCode ?? "");
            res.SourceMap.RegisterSourceLines(safeRootName, rootLines);

            HashSet<string> activeStack = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (!string.IsNullOrEmpty(rootBaseDir) && !string.Equals(safeRootName, "<inline>", StringComparison.Ordinal))
            {
                try
                {
                    string rootFull = Path.GetFullPath(Path.Combine(rootBaseDir, safeRootName));
                    activeStack.Add(rootFull);
                }
                catch
                {
                }
            }

            HashSet<string> includedSeen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            StringBuilder merged = new StringBuilder((rawCode != null ? rawCode.Length : 0) + 256);
            int totalBytes = 0;

            bool ok = ExpandLinesRecursive(
                rootLines,
                safeRootName,
                rootBaseDir,
                isJsx,
                0,
                activeStack,
                includedSeen,
                res,
                merged,
                ref totalBytes);

            if (!ok)
            {
                res.Ok = false;
                return res;
            }

            res.Ok = true;
            res.ExpandedCode = merged.ToString();
            return res;
        }

        private static bool ExpandLinesRecursive(
            string[] lines,
            string currentSourceName,
            string currentBaseDir,
            bool isJsx,
            int depth,
            HashSet<string> activeStack,
            HashSet<string> includedSeen,
            ScriptDirectiveExpansionResult res,
            StringBuilder merged,
            ref int totalBytes)
        {
            Regex includeRx = isJsx ? JsxIncludeDirectiveRegex : PsIncludeDirectiveRegex;

            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                int origLineNum = i + 1;

                Match incMatch = includeRx.Match(line);
                if (incMatch.Success)
                {
                    string incTarget = incMatch.Groups[1].Value.Trim();
                    if (depth + 1 > ScriptMaxIncludeDepth)
                    {
                        res.ErrorCode = "INCLUDE_DEPTH_EXCEEDED";
                        res.ErrorMessage = "@cu-include max recursion depth (" + ScriptMaxIncludeDepth.ToString(CultureInfo.InvariantCulture) + ") exceeded at " + currentSourceName + ":" + origLineNum.ToString(CultureInfo.InvariantCulture) + " ('" + incTarget + "').";
                        res.RecoveryHint = "Flatten nested @cu-include directives so depth stays <= " + ScriptMaxIncludeDepth.ToString(CultureInfo.InvariantCulture) + ".";
                        return false;
                    }

                    string resolvedPath;
                    string pathErrCode;
                    string pathErrMsg;
                    if (!TryResolveAllowedScriptPath(incTarget, currentBaseDir, true, out resolvedPath, out pathErrCode, out pathErrMsg))
                    {
                        res.ErrorCode = pathErrCode;
                        res.ErrorMessage = pathErrMsg + " (at " + currentSourceName + ":" + origLineNum.ToString(CultureInfo.InvariantCulture) + ")";
                        res.RecoveryHint = string.Equals(pathErrCode, "INCLUDE_PATH_DENIED", StringComparison.Ordinal)
                            ? "Place shared helper libraries inside plugin recipes/lib/, Temp, brain scratch/, or active workspace with extension .ps1/.jsx/.js/.txt."
                            : "Verify the @cu-include path exists relative to plugin root (e.g. recipes/lib/ps_helpers.jsx) or the current script.";
                        return false;
                    }

                    if (activeStack.Contains(resolvedPath))
                    {
                        res.ErrorCode = "INCLUDE_CYCLE_DETECTED";
                        res.ErrorMessage = "Circular @cu-include detected: '" + Path.GetFileName(resolvedPath) + "' (at " + currentSourceName + ":" + origLineNum.ToString(CultureInfo.InvariantCulture) + ").";
                        res.RecoveryHint = "Remove the cyclic @cu-include reference between helper files.";
                        return false;
                    }

                    string childContent;
                    try
                    {
                        FileInfo fi = new FileInfo(resolvedPath);
                        if (fi.Length > ScriptMaxMergedBytes)
                        {
                            res.ErrorCode = "INCLUDE_SIZE_EXCEEDED";
                            res.ErrorMessage = "Included file '" + Path.GetFileName(resolvedPath) + "' exceeds 256 KB cap.";
                            res.RecoveryHint = "Keep merged script + @cu-include libraries under 256 KB.";
                            return false;
                        }
                        childContent = File.ReadAllText(resolvedPath, Encoding.UTF8);
                    }
                    catch (Exception ex)
                    {
                        res.ErrorCode = "INCLUDE_READ_FAILED";
                        res.ErrorMessage = "Failed to read included file '" + incTarget + "': " + ex.Message;
                        res.RecoveryHint = "Check read permissions for the included helper file.";
                        return false;
                    }

                    string childSourceName = Path.GetFileName(resolvedPath);
                    string childBaseDir = Path.GetDirectoryName(resolvedPath);
                    string[] childLines = SplitLinesPreservingNumbers(childContent);
                    res.SourceMap.RegisterSourceLines(childSourceName, childLines);

                    if (includedSeen.Add(resolvedPath))
                    {
                        res.IncludedFiles.Add(childSourceName);
                    }

                    activeStack.Add(resolvedPath);
                    bool childOk = ExpandLinesRecursive(
                        childLines,
                        childSourceName,
                        childBaseDir,
                        isJsx,
                        depth + 1,
                        activeStack,
                        includedSeen,
                        res,
                        merged,
                        ref totalBytes);
                    activeStack.Remove(resolvedPath);

                    if (!childOk)
                    {
                        return false;
                    }
                    continue;
                }

                int lineBytes = Encoding.UTF8.GetByteCount(line) + 1;
                totalBytes += lineBytes;
                if (totalBytes > ScriptMaxMergedBytes)
                {
                    res.ErrorCode = "INCLUDE_SIZE_EXCEEDED";
                    res.ErrorMessage = "Expanded script exceeds maximum merged size of 256 KB.";
                    res.RecoveryHint = "Reduce included libraries or split the script into smaller calls.";
                    return false;
                }

                if (merged.Length > 0)
                {
                    merged.Append('\n');
                }
                merged.Append(line);
                res.SourceMap.AddEntry(currentSourceName, origLineNum, line);
            }

            return true;
        }

        // ====================================================================
        // OPT-2: @cu-step <Label> Splitter (Zero pause_ms, Fail-Fast Ready)
        // ====================================================================
        internal static ScriptStepSplitResult SplitScriptSteps(
            string expandedCode,
            ScriptSourceMap expandedMap,
            bool isJsx)
        {
            ScriptStepSplitResult result = new ScriptStepSplitResult();
            if (expandedMap == null || expandedMap.Entries.Count == 0)
            {
                result.HasSteps = false;
                return result;
            }

            Regex stepRx = isJsx ? JsxStepDirectiveRegex : PsStepDirectiveRegex;
            bool foundAnyStep = false;
            for (int i = 0; i < expandedMap.Entries.Count; i++)
            {
                if (stepRx.IsMatch(expandedMap.Entries[i].LineText))
                {
                    foundAnyStep = true;
                    break;
                }
            }

            if (!foundAnyStep)
            {
                result.HasSteps = false;
                return result;
            }

            result.HasSteps = true;
            List<SourceMapEntry> prologue = new List<SourceMapEntry>();
            List<string> stepLabels = new List<string>();
            List<List<SourceMapEntry>> stepBodies = new List<List<SourceMapEntry>>();
            List<SourceMapEntry> currentBody = null;

            for (int i = 0; i < expandedMap.Entries.Count; i++)
            {
                SourceMapEntry entry = expandedMap.Entries[i];
                Match m = stepRx.Match(entry.LineText);
                if (m.Success)
                {
                    string rawLabel = m.Groups[1].Value;
                    // Strictly strip any pause_ms token without ever sleeping
                    string cleanLabel = StepPauseStripRegex.Replace(rawLabel, "").Trim().TrimEnd(',', ';', '|').Trim();
                    if (cleanLabel.Length == 0)
                    {
                        cleanLabel = "Step " + (stepLabels.Count + 1).ToString(CultureInfo.InvariantCulture);
                    }
                    if (cleanLabel.Length > 80)
                    {
                        cleanLabel = cleanLabel.Substring(0, 80);
                    }
                    stepLabels.Add(cleanLabel);
                    currentBody = new List<SourceMapEntry>();
                    stepBodies.Add(currentBody);
                }
                else
                {
                    if (currentBody == null)
                    {
                        prologue.Add(entry);
                    }
                    else
                    {
                        currentBody.Add(entry);
                    }
                }
            }

            for (int s = 0; s < stepLabels.Count; s++)
            {
                ScriptStepSegment seg = new ScriptStepSegment();
                seg.Index = s;
                seg.Label = stepLabels[s];
                seg.SourceMap = new ScriptSourceMap();

                foreach (KeyValuePair<string, string[]> kv in expandedMap.FileLinesBySource)
                {
                    seg.SourceMap.RegisterSourceLines(kv.Key, kv.Value);
                }

                StringBuilder sb = new StringBuilder();
                for (int pIdx = 0; pIdx < prologue.Count; pIdx++)
                {
                    SourceMapEntry pe = prologue[pIdx];
                    if (sb.Length > 0) sb.Append('\n');
                    sb.Append(pe.LineText);
                    seg.SourceMap.AddEntry(pe.SourceName, pe.OriginalLine, pe.LineText);
                }

                List<SourceMapEntry> body = stepBodies[s];
                for (int bIdx = 0; bIdx < body.Count; bIdx++)
                {
                    SourceMapEntry be = body[bIdx];
                    if (sb.Length > 0) sb.Append('\n');
                    sb.Append(be.LineText);
                    seg.SourceMap.AddEntry(be.SourceName, be.OriginalLine, be.LineText);
                }

                seg.Code = sb.ToString();
                result.Steps.Add(seg);
            }

            return result;
        }

        // ====================================================================
        // OPT-1 & OPT-3: Source Map Error Context & Contextual Recovery Hints
        // ====================================================================
        internal static bool TryExtractReportedLine(string errorText, out int reportedLine)
        {
            reportedLine = 0;
            if (string.IsNullOrEmpty(errorText)) return false;
            Match m = ReportedLineRegex.Match(errorText);
            if (!m.Success) return false;
            int val;
            if (int.TryParse(m.Groups[1].Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out val) && val > 0)
            {
                reportedLine = val;
                return true;
            }
            return false;
        }

        internal static bool BuildMappedErrorContext(
            ScriptSourceMap map,
            int reportedLine,
            out string sourceFile,
            out int sourceLine,
            out string codeContext)
        {
            sourceFile = null;
            sourceLine = 0;
            codeContext = null;

            if (map == null || map.Entries.Count == 0 || reportedLine <= 0)
            {
                return false;
            }

            int idx = reportedLine - 1;
            if (idx < 0) idx = 0;
            if (idx >= map.Entries.Count) idx = map.Entries.Count - 1;

            SourceMapEntry entry = map.Entries[idx];
            sourceFile = entry.SourceName;
            sourceLine = entry.OriginalLine;

            string[] origLines;
            if (map.FileLinesBySource.TryGetValue(sourceFile, out origLines) && origLines != null && origLines.Length > 0)
            {
                int startLn = Math.Max(1, sourceLine - 2);
                int endLn = Math.Min(origLines.Length, sourceLine + 2);
                StringBuilder ctx = new StringBuilder(256);
                for (int ln = startLn; ln <= endLn; ln++)
                {
                    string rawText = origLines[ln - 1] ?? "";
                    string trimmed = rawText.TrimEnd();
                    if (trimmed.Length > 72)
                    {
                        trimmed = trimmed.Substring(0, 69) + "...";
                    }
                    if (ctx.Length > 0) ctx.Append('\n');
                    ctx.Append(ln == sourceLine ? "> " : "  ");
                    ctx.Append(ln.ToString(CultureInfo.InvariantCulture));
                    ctx.Append(": ");
                    ctx.Append(trimmed);
                }
                string built = ctx.ToString();
                if (built.Length > 320)
                {
                    built = built.Substring(0, 317) + "...";
                }
                codeContext = built;
            }
            else if (!string.IsNullOrEmpty(entry.LineText))
            {
                string single = "> " + sourceLine.ToString(CultureInfo.InvariantCulture) + ": " + entry.LineText.TrimEnd();
                if (single.Length > 320) single = single.Substring(0, 317) + "...";
                codeContext = single;
            }

            return true;
        }

        internal static string BuildContextualScriptRecoveryHint(
            string mode,
            string errorText,
            string sourceFile,
            int sourceLine)
        {
            string err = errorText ?? "";
            string lower = err.ToLowerInvariant();
            string loc = (!string.IsNullOrEmpty(sourceFile) && sourceLine > 0)
                ? (" (" + sourceFile + ":" + sourceLine.ToString(CultureInfo.InvariantCulture) + ")")
                : "";

            // 1. Timeout
            if (lower.IndexOf("timed out", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("com_timeout", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("com_eval_timeout", StringComparison.Ordinal) >= 0)
            {
                return "Execution timed out" + loc + ": close any blocking modal dialog, split work with @cu-step, or increase timeout_ms (up to 90000ms adobe_jsx / 60000ms com_eval).";
            }

            // 2. File I/O / unsupported format / bad magic bytes
            if (lower.IndexOf("could not complete", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("not the right kind of document", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("cannot find path", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("file not found", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("does not exist", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("access is denied", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("access denied", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("corrupt", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("invalid image", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("unsupported format", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("cannot open", StringComparison.Ordinal) >= 0)
            {
                return "File/IO or format error" + loc + ": verify file existence, read/write permissions, and real file format/magic bytes (e.g. a .jpg that is actually WebP or PNG).";
            }

            // 3. Syntax / Parser errors
            if (lower.IndexOf("syntaxerror", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("parsererror", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("parseexception", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("unexpected token", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("token imprevisto", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("parentcontainserrorrecordexception", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("expected ", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("missing closing", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("unterminated", StringComparison.Ordinal) >= 0)
            {
                if (string.Equals(mode, "adobe_jsx", StringComparison.OrdinalIgnoreCase))
                {
                    return "ExtendScript syntax error" + loc + ": use pure ES3 (var, function(){}; avoid let, const, arrow functions, template literals).";
                }
                return "PowerShell syntax error" + loc + ": com_eval executes PowerShell (not Python/JS); use $app/$com/$obj when prog_id is specified.";
            }

            // 4. API / Enum / Method / Property mismatch
            if (lower.IndexOf("does not have a value", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("not a function", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("no such element", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("method invocation failed", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("cannot be found", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("is not a constructor", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("undefined is not an object", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("member not found", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("0x80020006", StringComparison.Ordinal) >= 0 ||
                lower.IndexOf("enum", StringComparison.Ordinal) >= 0)
            {
                return "API/enum or COM member mismatch" + loc + ": verify supported members/enums for this app version using cu_script(mode:'com_inspect') or cu_script(mode:'recipe_help').";
            }

            // 5. Generic contextual fallback
            if (string.Equals(mode, "adobe_jsx", StringComparison.OrdinalIgnoreCase))
            {
                return "ExtendScript failed" + loc + ": inspect code_context, verify active document state and ES3 syntax, or check cu_script(mode:'recipe_help').";
            }
            return "com_eval failed" + loc + ": inspect stderr/code_context and verify COM members via cu_script(mode:'com_inspect') or mode:'recipe_help'.";
        }

        // ====================================================================
        // OPT-6: Inline verify_summary (<15ms, 32x32 LockBits, Zero File Lock)
        // ====================================================================
        internal static Dictionary<string, object> BuildVisualVerifySummary(string imagePath, string trackerKey)
        {
            if (string.IsNullOrEmpty(imagePath) || !File.Exists(imagePath))
            {
                return null;
            }
            try
            {
                byte[] rawBytes = File.ReadAllBytes(imagePath);
                if (rawBytes == null || rawBytes.Length == 0)
                {
                    return null;
                }
                using (MemoryStream ms = new MemoryStream(rawBytes))
                using (Bitmap bmp = new Bitmap(ms))
                {
                    return BuildVisualVerifySummaryFromBitmap(bmp, rawBytes.Length, trackerKey);
                }
            }
            catch
            {
                return null;
            }
        }

        internal static Dictionary<string, object> BuildVisualVerifySummaryFromBitmap(
            Bitmap bmp,
            long fileBytes,
            string trackerKey,
            int offsetX = 0,
            int offsetY = 0)
        {
            if (bmp == null || bmp.Width <= 0 || bmp.Height <= 0)
            {
                return null;
            }

            try
            {
                byte[] fp = ComputeThumbnailFingerprint32x32(bmp);
                if (fp == null || fp.Length != VisualThumbBytes)
                {
                    return null;
                }

                // Check uniform/monochrome (>= 99.5% of 1024 pixels within RGB delta <= 3 of pixel 0)
                byte b0 = fp[0];
                byte g0 = fp[1];
                byte r0 = fp[2];
                int sameCount = 0;
                for (int i = 0; i < VisualThumbBytes; i += 3)
                {
                    int db = fp[i] - b0; if (db < 0) db = -db;
                    int dg = fp[i + 1] - g0; if (dg < 0) dg = -dg;
                    int dr = fp[i + 2] - r0; if (dr < 0) dr = -dr;
                    if (db <= 3 && dg <= 3 && dr <= 3)
                    {
                        sameCount++;
                    }
                }
                bool isUniform = (sameCount * 1000 >= VisualThumbPixels * 995);

                bool hasPrev = false;
                double diffPct = 0.0;
                bool changed = false;
                bool hasChangedBbox = false;
                int bboxX = 0;
                int bboxY = 0;
                int bboxW = 0;
                int bboxH = 0;

                string safeKey = string.IsNullOrEmpty(trackerKey) ? "default" : trackerKey;
                lock (_visualFingerprintLock)
                {
                    byte[] prevFp;
                    if (_lastVisualFingerprintByKey.TryGetValue(safeKey, out prevFp) &&
                        prevFp != null &&
                        prevFp.Length == VisualThumbBytes)
                    {
                        int diffPixels = 0;
                        int minTx = VisualThumbDim;
                        int minTy = VisualThumbDim;
                        int maxTx = -1;
                        int maxTy = -1;
                        for (int i = 0; i < VisualThumbBytes; i += 3)
                        {
                            int db = fp[i] - prevFp[i]; if (db < 0) db = -db;
                            int dg = fp[i + 1] - prevFp[i + 1]; if (dg < 0) dg = -dg;
                            int dr = fp[i + 2] - prevFp[i + 2]; if (dr < 0) dr = -dr;
                            if (db > 6 || dg > 6 || dr > 6)
                            {
                                diffPixels++;
                                int pixIdx = i / 3;
                                int tx = pixIdx % VisualThumbDim;
                                int ty = pixIdx / VisualThumbDim;
                                if (tx < minTx) minTx = tx;
                                if (ty < minTy) minTy = ty;
                                if (tx > maxTx) maxTx = tx;
                                if (ty > maxTy) maxTy = ty;
                            }
                        }
                        changed = (diffPixels > 0);
                        diffPct = changed ? Math.Max(0.1, Math.Round((diffPixels * 100.0) / (double)VisualThumbPixels, 1)) : 0.0;
                        hasPrev = true;

                        if (changed && maxTx >= minTx && maxTy >= minTy)
                        {
                            int bx = (minTx * bmp.Width) / VisualThumbDim;
                            int by = (minTy * bmp.Height) / VisualThumbDim;
                            int bx2 = (((maxTx + 1) * bmp.Width) + VisualThumbDim - 1) / VisualThumbDim;
                            int by2 = (((maxTy + 1) * bmp.Height) + VisualThumbDim - 1) / VisualThumbDim;
                            if (bx < 0) bx = 0;
                            if (by < 0) by = 0;
                            if (bx2 > bmp.Width) bx2 = bmp.Width;
                            if (by2 > bmp.Height) by2 = bmp.Height;
                            int bw = bx2 - bx;
                            int bh = by2 - by;
                            if (bw > 0 && bh > 0)
                            {
                                bboxX = offsetX + bx;
                                bboxY = offsetY + by;
                                bboxW = bw;
                                bboxH = bh;
                                hasChangedBbox = true;
                            }
                        }
                    }

                    // Update LRU (cap 32 keys)
                    _lastVisualFingerprintByKey[safeKey] = fp;
                    _visualFingerprintLruOrder.Remove(safeKey);
                    _visualFingerprintLruOrder.Add(safeKey);
                    while (_visualFingerprintLruOrder.Count > MaxVisualFingerprintKeys)
                    {
                        string oldest = _visualFingerprintLruOrder[0];
                        _visualFingerprintLruOrder.RemoveAt(0);
                        _lastVisualFingerprintByKey.Remove(oldest);
                    }
                }

                Dictionary<string, object> summary = new Dictionary<string, object>();
                summary["width"] = bmp.Width;
                summary["height"] = bmp.Height;
                if (fileBytes > 0)
                {
                    summary["bytes"] = fileBytes;
                }
                if (hasPrev)
                {
                    summary["visual_diff_pct"] = diffPct;
                    summary["changed"] = changed;
                    if (changed && hasChangedBbox)
                    {
                        summary["changed_bbox"] = new int[] { bboxX, bboxY, bboxW, bboxH };
                    }
                }
                if (isUniform)
                {
                    summary["uniform"] = true;
                    summary["hint"] = "Visual output appears uniform/blank; verify target rendering.";
                }
                return summary;
            }
            catch
            {
                return null;
            }
        }

        private static byte[] ComputeThumbnailFingerprint32x32(Bitmap src)
        {
            using (Bitmap thumb = new Bitmap(VisualThumbDim, VisualThumbDim, PixelFormat.Format24bppRgb))
            {
                using (Graphics g = Graphics.FromImage(thumb))
                {
                    g.CompositingMode = CompositingMode.SourceCopy;
                    g.CompositingQuality = CompositingQuality.HighSpeed;
                    g.InterpolationMode = InterpolationMode.Bilinear;
                    g.PixelOffsetMode = PixelOffsetMode.Half;
                    g.DrawImage(src, new Rectangle(0, 0, VisualThumbDim, VisualThumbDim));
                }

                BitmapData bd = thumb.LockBits(
                    new Rectangle(0, 0, VisualThumbDim, VisualThumbDim),
                    ImageLockMode.ReadOnly,
                    PixelFormat.Format24bppRgb);
                try
                {
                    byte[] result = new byte[VisualThumbBytes];
                    int rowBytes = VisualThumbDim * 3;
                    int stride = bd.Stride;
                    IntPtr basePtr = bd.Scan0;
                    for (int y = 0; y < VisualThumbDim; y++)
                    {
                        IntPtr rowPtr = new IntPtr(basePtr.ToInt64() + ((long)y * (long)stride));
                        Marshal.Copy(rowPtr, result, y * rowBytes, rowBytes);
                    }
                    return result;
                }
                finally
                {
                    thumb.UnlockBits(bd);
                }
            }
        }
    }
}
