// ============================================================================
// Module 19/19: Scripting/PersistentPowerShellRunner.cs
// OPT-5: Lazy Persistent PowerShell -STA Runner with Isolated Scope (& { ... }),
//        Deterministic Stdout Framing, Auto-Recycle & Guaranteed Clean Shutdown
// Pure C# 5 / .NET Framework 4.0 x64 - Zero External Dependencies
// ============================================================================
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;

namespace Antigravity.ComputerUse
{
    internal sealed class PowerShellExecResult
    {
        public bool TimedOut;
        public bool Aborted;
        public int ExitCode;
        public string Stdout;
        public string Stderr;
        public bool Truncated;
        public long DurationMs;
        public bool InfraFailed;
    }

    internal sealed class PersistentPowerShellRunner : IDisposable
    {
        private const int MaxExecutionsPerProcess = 25;
        private const int StartupReadyTimeoutMs = 8000;
        private const string ReadyMarker = "__CU_PS_READY__";

        private sealed class ActiveCommandState
        {
            public readonly string ErrBeginMarker;
            public readonly string ErrEndMarker;
            public readonly string DonePrefix;
            public readonly int MaxOutputBytes;
            public readonly ManualResetEvent DoneEvent = new ManualResetEvent(false);

            public readonly StringBuilder StdoutBuf = new StringBuilder(256);
            public readonly StringBuilder FramedErrBuf = new StringBuilder(128);
            public readonly StringBuilder RawStderrBuf = new StringBuilder(128);

            public int StdoutBytes = 0;
            public int ErrBytes = 0;
            public bool Truncated = false;
            public bool InErrBlock = false;
            public bool Completed = false;
            public bool ProcessExitedEarly = false;
            public int ExitCode = 0;

            public ActiveCommandState(string token, int maxOutputBytes)
            {
                ErrBeginMarker = "__CU_PS_ERR_B_" + token + "__";
                ErrEndMarker = "__CU_PS_ERR_E_" + token + "__";
                DonePrefix = "__CU_PS_DONE_" + token + "__";
                MaxOutputBytes = maxOutputBytes > 0 ? maxOutputBytes : 8192;
            }

            public void AppendCapped(StringBuilder target, ref int counter, string text, bool appendNewline)
            {
                if (Truncated) return;
                string toAdd = appendNewline ? (text + "\n") : text;
                int addBytes = Encoding.UTF8.GetByteCount(toAdd);
                if (counter + addBytes <= MaxOutputBytes)
                {
                    target.Append(toAdd);
                    counter += addBytes;
                }
                else
                {
                    int remaining = MaxOutputBytes - counter;
                    if (remaining > 0)
                    {
                        target.Append(TruncateUtf8Safe(toAdd, remaining));
                        counter = MaxOutputBytes;
                    }
                    Truncated = true;
                }
            }
        }

        private sealed class PsSession : IDisposable
        {
            private readonly object _cmdLock = new object();
            private readonly ManualResetEvent _readyEvent = new ManualResetEvent(false);
            private Process _proc;
            private Thread _outThread;
            private Thread _errThread;
            private ActiveCommandState _activeCmd;
            private volatile bool _isReady = false;
            private volatile bool _hasExited = false;
            private volatile bool _disposed = false;

            public bool HasExited
            {
                get
                {
                    if (_hasExited || _disposed || _proc == null) return true;
                    try { return _proc.HasExited; } catch { return true; }
                }
            }

            public bool StartAndAwaitReady(int timeoutMs)
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = "powershell.exe";
                psi.Arguments = "-NoProfile -NoLogo -NonInteractive -STA -ExecutionPolicy Bypass -Command -";
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardInput = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;

                _proc = new Process();
                _proc.StartInfo = psi;
                _proc.Start();

                _outThread = new Thread(new ThreadStart(StdoutReaderLoop));
                _outThread.IsBackground = true;
                _outThread.Name = "CuPersistentPsOut";
                _outThread.Start();

                _errThread = new Thread(new ThreadStart(StderrReaderLoop));
                _errThread.IsBackground = true;
                _errThread.Name = "CuPersistentPsErr";
                _errThread.Start();

                // Single-line pure ASCII init (safe on any .NET 4.0 stdin codepage)
                string initLine = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';[Console]::Out.WriteLine('" + ReadyMarker + "');[Console]::Out.Flush()";
                _proc.StandardInput.WriteLine(initLine);
                _proc.StandardInput.Flush();

                int waitMs = timeoutMs > 0 ? Math.Min(timeoutMs, StartupReadyTimeoutMs) : StartupReadyTimeoutMs;
                if (!_readyEvent.WaitOne(waitMs))
                {
                    return false;
                }
                return _isReady && !HasExited;
            }

            public bool RunCommand(string psScript, int timeoutMs, int maxOutputBytes, WaitHandle stopEvent, out PowerShellExecResult execResult)
            {
                execResult = new PowerShellExecResult();
                execResult.Stdout = "";
                execResult.Stderr = "";
                execResult.ExitCode = -1;

                if (stopEvent != null && stopEvent.WaitOne(0))
                {
                    execResult.Aborted = true;
                    return true;
                }

                if (HasExited)
                {
                    execResult.InfraFailed = true;
                    return false;
                }

                string token = Guid.NewGuid().ToString("N");
                string b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(psScript ?? ""));
                ActiveCommandState state = new ActiveCommandState(token, maxOutputBytes);

                // Single-line pure ASCII framing: decodes UTF-8 Base64 and runs inside isolated child scope (& $__cu_sb)
                string wrapperLine =
                    "$__cu_e=$null;$Error.Clear();$LASTEXITCODE=0;$ErrorActionPreference='Continue';" +
                    "try{" +
                    "$__cu_c=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('" + b64 + "'));" +
                    "$__cu_sb=[scriptblock]::Create($__cu_c);" +
                    "& $__cu_sb | Out-String -Stream -Width 4096 | ForEach-Object { [Console]::Out.WriteLine($_) }" +
                    "}catch{" +
                    "$__cu_e=($_ | Out-String -Width 4096)" +
                    "};" +
                    "if($null -ne $__cu_e -and $__cu_e.Length -gt 0){" +
                    "[Console]::Out.WriteLine('" + state.ErrBeginMarker + "');" +
                    "[Console]::Out.Write($__cu_e);" +
                    "if(-not $__cu_e.EndsWith(\"`n\")){[Console]::Out.WriteLine('')};" +
                    "[Console]::Out.WriteLine('" + state.ErrEndMarker + "');" +
                    "[Console]::Out.WriteLine('" + state.DonePrefix + "1')" +
                    "}else{" +
                    "$__cu_ec=0;if($LASTEXITCODE -is [int] -and $LASTEXITCODE -ne 0){$__cu_ec=$LASTEXITCODE};" +
                    "[Console]::Out.WriteLine('" + state.DonePrefix + "'+$__cu_ec)" +
                    "};" +
                    "[Console]::Out.Flush();$Error.Clear();" +
                    "Remove-Variable __cu_c,__cu_sb,__cu_e,__cu_ec -ErrorAction SilentlyContinue";

                lock (_cmdLock)
                {
                    _activeCmd = state;
                }

                try
                {
                    _proc.StandardInput.WriteLine(wrapperLine);
                    _proc.StandardInput.Flush();
                }
                catch
                {
                    lock (_cmdLock) { _activeCmd = null; }
                    execResult.InfraFailed = true;
                    return false;
                }

                bool signaled;
                bool abortedByStop = false;
                if (stopEvent != null)
                {
                    int waitIdx = WaitHandle.WaitAny(new WaitHandle[] { state.DoneEvent, stopEvent }, timeoutMs);
                    if (waitIdx == 1)
                    {
                        abortedByStop = true;
                        signaled = false;
                    }
                    else
                    {
                        signaled = (waitIdx == 0);
                    }
                }
                else
                {
                    signaled = state.DoneEvent.WaitOne(timeoutMs);
                }

                lock (_cmdLock)
                {
                    _activeCmd = null;
                }

                if (abortedByStop)
                {
                    execResult.Aborted = true;
                    execResult.ExitCode = -1;
                    execResult.Stdout = TrimSingleTrailingNewline(state.StdoutBuf.ToString());
                    execResult.Stderr = BuildMergedStderr(state);
                    execResult.Truncated = state.Truncated;
                    try { state.DoneEvent.Dispose(); } catch { }
                    return true;
                }

                if (!signaled)
                {
                    execResult.TimedOut = true;
                    execResult.ExitCode = -1;
                    execResult.Stdout = TrimSingleTrailingNewline(state.StdoutBuf.ToString());
                    execResult.Stderr = BuildMergedStderr(state);
                    execResult.Truncated = state.Truncated;
                    try { state.DoneEvent.Dispose(); } catch { }
                    return true;
                }

                if (state.ProcessExitedEarly && !state.Completed)
                {
                    int procExit = -1;
                    try
                    {
                        if (_proc != null)
                        {
                            _proc.WaitForExit(300);
                            if (_proc.HasExited) procExit = _proc.ExitCode;
                        }
                    }
                    catch
                    {
                    }
                    execResult.ExitCode = procExit;
                }
                else
                {
                    execResult.ExitCode = state.ExitCode;
                }

                execResult.Stdout = state.StdoutBuf.ToString();
                execResult.Stderr = BuildMergedStderr(state);
                execResult.Truncated = state.Truncated;
                try { state.DoneEvent.Dispose(); } catch { }
                return true;
            }

            private static string BuildMergedStderr(ActiveCommandState state)
            {
                string framed = state.FramedErrBuf.ToString().Trim();
                string raw = state.RawStderrBuf.ToString().Trim();
                if (framed.Length > 0 && raw.Length > 0 && framed.IndexOf(raw, StringComparison.Ordinal) < 0)
                {
                    return framed + "\n" + raw;
                }
                return framed.Length > 0 ? framed : raw;
            }

            private static string TrimSingleTrailingNewline(string s)
            {
                if (string.IsNullOrEmpty(s)) return "";
                return s;
            }

            private void StdoutReaderLoop()
            {
                try
                {
                    StreamReader reader = _proc.StandardOutput;
                    string line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        if (!_isReady)
                        {
                            if (line.IndexOf(ReadyMarker, StringComparison.Ordinal) >= 0)
                            {
                                _isReady = true;
                                try { _readyEvent.Set(); } catch { }
                            }
                            continue;
                        }

                        ActiveCommandState cmd;
                        lock (_cmdLock)
                        {
                            cmd = _activeCmd;
                        }
                        if (cmd == null) continue;

                        int doneIdx = line.IndexOf(cmd.DonePrefix, StringComparison.Ordinal);
                        if (doneIdx >= 0)
                        {
                            if (doneIdx > 0)
                            {
                                string prefix = line.Substring(0, doneIdx);
                                if (cmd.InErrBlock)
                                {
                                    cmd.AppendCapped(cmd.FramedErrBuf, ref cmd.ErrBytes, prefix, true);
                                }
                                else
                                {
                                    cmd.AppendCapped(cmd.StdoutBuf, ref cmd.StdoutBytes, prefix, false);
                                }
                            }
                            string ecStr = line.Substring(doneIdx + cmd.DonePrefix.Length).Trim();
                            int parsedEc = 0;
                            int.TryParse(ecStr, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsedEc);
                            cmd.ExitCode = parsedEc;
                            cmd.Completed = true;
                            try { cmd.DoneEvent.Set(); } catch { }
                            continue;
                        }

                        int errBegIdx = line.IndexOf(cmd.ErrBeginMarker, StringComparison.Ordinal);
                        if (errBegIdx >= 0)
                        {
                            if (errBegIdx > 0)
                            {
                                cmd.AppendCapped(cmd.StdoutBuf, ref cmd.StdoutBytes, line.Substring(0, errBegIdx), false);
                            }
                            cmd.InErrBlock = true;
                            continue;
                        }

                        if (cmd.InErrBlock)
                        {
                            int errEndIdx = line.IndexOf(cmd.ErrEndMarker, StringComparison.Ordinal);
                            if (errEndIdx >= 0)
                            {
                                if (errEndIdx > 0)
                                {
                                    cmd.AppendCapped(cmd.FramedErrBuf, ref cmd.ErrBytes, line.Substring(0, errEndIdx), true);
                                }
                                cmd.InErrBlock = false;
                                continue;
                            }
                            cmd.AppendCapped(cmd.FramedErrBuf, ref cmd.ErrBytes, line, true);
                        }
                        else
                        {
                            cmd.AppendCapped(cmd.StdoutBuf, ref cmd.StdoutBytes, line, true);
                        }
                    }
                }
                catch
                {
                }
                finally
                {
                    _hasExited = true;
                    try { _readyEvent.Set(); } catch { }
                    ActiveCommandState pending;
                    lock (_cmdLock) { pending = _activeCmd; }
                    if (pending != null && !pending.Completed)
                    {
                        pending.ProcessExitedEarly = true;
                        try { pending.DoneEvent.Set(); } catch { }
                    }
                }
            }

            private void StderrReaderLoop()
            {
                try
                {
                    StreamReader reader = _proc.StandardError;
                    string line;
                    while ((line = reader.ReadLine()) != null)
                    {
                        ActiveCommandState cmd;
                        lock (_cmdLock)
                        {
                            cmd = _activeCmd;
                        }
                        if (cmd != null && !string.IsNullOrEmpty(line))
                        {
                            cmd.AppendCapped(cmd.RawStderrBuf, ref cmd.ErrBytes, line, true);
                        }
                    }
                }
                catch
                {
                }
            }

            public void Dispose()
            {
                if (_disposed) return;
                _disposed = true;
                _hasExited = true;

                try
                {
                    if (_proc != null)
                    {
                        try
                        {
                            if (!_proc.HasExited)
                            {
                                _proc.Kill();
                                _proc.WaitForExit(350);
                            }
                        }
                        catch
                        {
                        }
                        try { _proc.Dispose(); } catch { }
                        _proc = null;
                    }
                }
                catch
                {
                }

                try { _readyEvent.Set(); } catch { }
                try { _readyEvent.Dispose(); } catch { }
            }
        }

        private readonly object _execLock = new object();
        private PsSession _session = null;
        private int _execCount = 0;
        private volatile bool _disposed = false;

        public PersistentPowerShellRunner()
        {
            try
            {
                AppDomain.CurrentDomain.ProcessExit += OnProcessExit;
            }
            catch
            {
            }
        }

        private void OnProcessExit(object sender, EventArgs e)
        {
            Dispose();
        }

        public PowerShellExecResult Execute(string psScript, int timeoutMs, int maxOutputBytes, WaitHandle stopEvent = null)
        {
            Stopwatch sw = Stopwatch.StartNew();
            PowerShellExecResult res = new PowerShellExecResult();
            res.Stdout = "";
            res.Stderr = "";
            res.ExitCode = -1;

            if (stopEvent != null && stopEvent.WaitOne(0))
            {
                res.Aborted = true;
                sw.Stop();
                res.DurationMs = sw.ElapsedMilliseconds;
                return res;
            }

            if (_disposed)
            {
                res.InfraFailed = true;
                sw.Stop();
                res.DurationMs = sw.ElapsedMilliseconds;
                return res;
            }

            lock (_execLock)
            {
                if (_disposed)
                {
                    res.InfraFailed = true;
                    sw.Stop();
                    res.DurationMs = sw.ElapsedMilliseconds;
                    return res;
                }

                try
                {
                    if (_session == null || _session.HasExited || _execCount >= MaxExecutionsPerProcess)
                    {
                        RecycleSessionLocked();
                        if (stopEvent != null && stopEvent.WaitOne(0))
                        {
                            res.Aborted = true;
                            sw.Stop();
                            res.DurationMs = sw.ElapsedMilliseconds;
                            return res;
                        }
                        PsSession fresh = new PsSession();
                        if (!fresh.StartAndAwaitReady(timeoutMs))
                        {
                            fresh.Dispose();
                            res.InfraFailed = true;
                            sw.Stop();
                            res.DurationMs = sw.ElapsedMilliseconds;
                            return res;
                        }
                        _session = fresh;
                        _execCount = 0;
                    }

                    int remainingMs = timeoutMs - (int)sw.ElapsedMilliseconds;
                    if (remainingMs < 500) remainingMs = 500;

                    PowerShellExecResult runOut;
                    bool ran = _session.RunCommand(psScript, remainingMs, maxOutputBytes, stopEvent, out runOut);
                    if (!ran || runOut.InfraFailed)
                    {
                        RecycleSessionLocked();
                        res.InfraFailed = true;
                        sw.Stop();
                        res.DurationMs = sw.ElapsedMilliseconds;
                        return res;
                    }

                    if (runOut.Aborted)
                    {
                        RecycleSessionLocked();
                        sw.Stop();
                        runOut.DurationMs = sw.ElapsedMilliseconds;
                        return runOut;
                    }

                    _execCount++;

                    // Auto-recycle cleanly after timeout, script error (non-zero exit), process exit, or MaxExecutionsPerProcess (25)
                    if (runOut.TimedOut || runOut.ExitCode != 0 || _session.HasExited || _execCount >= MaxExecutionsPerProcess)
                    {
                        RecycleSessionLocked();
                    }

                    sw.Stop();
                    runOut.DurationMs = sw.ElapsedMilliseconds;
                    return runOut;
                }
                catch
                {
                    RecycleSessionLocked();
                    res.InfraFailed = true;
                    sw.Stop();
                    res.DurationMs = sw.ElapsedMilliseconds;
                    return res;
                }
            }
        }

        private void RecycleSessionLocked()
        {
            if (_session != null)
            {
                try { _session.Dispose(); } catch { }
                _session = null;
            }
            _execCount = 0;
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try
            {
                AppDomain.CurrentDomain.ProcessExit -= OnProcessExit;
            }
            catch
            {
            }
            lock (_execLock)
            {
                RecycleSessionLocked();
            }
        }

        private static string TruncateUtf8Safe(string input, int maxBytes)
        {
            if (string.IsNullOrEmpty(input) || maxBytes <= 0) return "";
            byte[] bytes = Encoding.UTF8.GetBytes(input);
            if (bytes.Length <= maxBytes) return input;
            int len = maxBytes;
            while (len > 0 && (bytes[len] & 0xC0) == 0x80)
            {
                len--;
            }
            return Encoding.UTF8.GetString(bytes, 0, len);
        }
    }
}
