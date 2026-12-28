// Only compiled into the Explorer-side drop host in the hidden session.
// Keep the production protocol on the original stdin/stdout pipes.
namespace ClaudeFilePaste
{
    using System;
    using System.Diagnostics;
    using System.IO;
    using System.Security;
    using System.Threading;

    public static class ExplorerPeer
    {
        const string Command = "-d Claude-WSL -u root --cd / --exec /usr/local/sbin/claude-workspace " +
            "run 127.0.0.1 /usr/local/libexec/claude-clipboard-files drop select";
        static SecureString password;
        static string sample;

        public static void Arm(string path, SecureString secret)
        {
            if (sample != null || secret == null || secret.Length == 0 || !File.Exists(path))
                throw new InvalidOperationException();
            sample = Path.GetFullPath(path);
            password = secret;
        }

        public static void Bind(ProcessStartInfo si, string[] sources)
        {
            if (sources == null || sources.Length != 1 ||
                !String.Equals(sources[0], sample, StringComparison.OrdinalIgnoreCase) ||
                si.FileName != Path.Combine(Environment.SystemDirectory, "wsl.exe") || si.Arguments != Command ||
                si.UseShellExecute || !si.CreateNoWindow || !si.RedirectStandardInput ||
                !si.RedirectStandardOutput || !si.RedirectStandardError)
                throw new InvalidOperationException("Unexpected Explorer transfer");

            // CreateProcessWithLogonW uses the test user's WSL registration.
            // Never launch on the seat owner's account or pass its environment.
            var secret = Interlocked.Exchange(ref password, null);
            if (secret == null) throw new InvalidOperationException("No test logon");
            si.UserName = "CWDesktopTest";
            si.Domain = Environment.MachineName;
            si.Password = secret;
            si.LoadUserProfile = true;
            si.WorkingDirectory = Environment.SystemDirectory;
            si.EnvironmentVariables.Clear();
            si.EnvironmentVariables["SystemRoot"] = Environment.GetEnvironmentVariable("SystemRoot");
            si.EnvironmentVariables["USERPROFILE"] = @"C:\Users\CWDesktopTest";
            si.EnvironmentVariables["WSL_UTF8"] = "1";
        }
    }
}
