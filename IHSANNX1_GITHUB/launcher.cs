using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Threading;

internal static class Program
{
    private const string RUNTIME_RES_NAME = "IHSANNX1.runtime.zip";

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool DeleteFileW(string lpFileName);

    private static bool IsDirectoryWritable(string dir)
    {
        try
        {
            Directory.CreateDirectory(dir);
            string probe = Path.Combine(dir, ".ihx_write_" + Process.GetCurrentProcess().Id + ".tmp");
            File.WriteAllText(probe, "1");
            File.Delete(probe);
            return true;
        }
        catch
        {
            return false;
        }
    }

    private static string ResolveAppDataRoot()
    {
        string localApp = "";
        try { localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData); } catch { }
        if (!string.IsNullOrEmpty(localApp))
        {
            string p = Path.Combine(localApp, "IHSANNX1");
            if (IsDirectoryWritable(p)) return p;
        }
        string temp = Path.GetTempPath();
        string tp = Path.Combine(temp, "IHSANNX1_rt");
        if (IsDirectoryWritable(tp)) return tp;
        return AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    }

    private static string ComputeStreamHash8(Stream s)
    {
        s.Position = 0;
        using (SHA256 sha = SHA256.Create())
        {
            byte[] h = sha.ComputeHash(s);
            return BitConverter.ToString(h, 0, 4).Replace("-", "").ToLowerInvariant();
        }
    }

    private static string EnsureEmbeddedRuntime(string appDataRoot, out string errorMsg)
    {
        errorMsg = null;
        Assembly asm = Assembly.GetExecutingAssembly();
        using (Stream res = asm.GetManifestResourceStream(RUNTIME_RES_NAME))
        {
            if (res == null)
            {
                return null;
            }

            string tag = ComputeStreamHash8(res);
            string targetDir = Path.Combine(appDataRoot, "rt_" + tag);
            string readyMarker = Path.Combine(targetDir, ".ready");
            string hostExe = Path.Combine(targetDir, "ihx_host.exe");
            string pyDll = Path.Combine(targetDir, "python313.dll");
            string backendPy = Path.Combine(targetDir, "backend.py");

            if (File.Exists(readyMarker) && File.Exists(hostExe) && File.Exists(pyDll) && File.Exists(backendPy))
            {
                return targetDir;
            }

            bool createdNew;
            using (Mutex mtx = new Mutex(false, "Local\\IHSANNX1_Extract_" + tag, out createdNew))
            {
                bool acquired = false;
                try
                {
                    acquired = mtx.WaitOne(TimeSpan.FromSeconds(120));
                }
                catch (AbandonedMutexException)
                {
                    acquired = true;
                }

                try
                {
                    if (File.Exists(readyMarker) && File.Exists(hostExe) && File.Exists(pyDll) && File.Exists(backendPy))
                    {
                        return targetDir;
                    }

                    // Ekstrak langsung ke targetDir di bawah Mutex (tulis .ready di paling akhir agar bebas gagal Directory.Move oleh antivirus)
                    try
                    {
                        if (File.Exists(readyMarker)) File.Delete(readyMarker);
                    }
                    catch { }
                    Directory.CreateDirectory(targetDir);
                    string targetFull = Path.GetFullPath(targetDir) + "\\";

                    res.Position = 0;
                    using (ZipArchive zip = new ZipArchive(res, ZipArchiveMode.Read, true))
                    {
                        foreach (ZipArchiveEntry entry in zip.Entries)
                        {
                            string relPath = entry.FullName.Replace('/', '\\').TrimStart('\\');
                            if (string.IsNullOrEmpty(relPath)) continue;
                            string dstPath = Path.GetFullPath(Path.Combine(targetDir, relPath));
                            if (!dstPath.StartsWith(targetFull, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }
                            if (entry.FullName.EndsWith("/") || entry.FullName.EndsWith("\\"))
                            {
                                Directory.CreateDirectory(dstPath);
                                continue;
                            }
                            string parent = Path.GetDirectoryName(dstPath);
                            if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);
                            using (Stream es = entry.Open())
                            using (FileStream fs = new FileStream(dstPath, FileMode.Create, FileAccess.Write, FileShare.None))
                            {
                                es.CopyTo(fs);
                            }
                        }
                    }

                    File.WriteAllText(readyMarker, tag);

                    try
                    {
                        foreach (string oldDir in Directory.GetDirectories(appDataRoot, "rt_*"))
                        {
                            if (!string.Equals(Path.GetFullPath(oldDir), Path.GetFullPath(targetDir), StringComparison.OrdinalIgnoreCase))
                            {
                                try { Directory.Delete(oldDir, true); } catch { }
                            }
                        }
                    }
                    catch { }

                    return targetDir;
                }
                catch (Exception ex)
                {
                    errorMsg = "Gagal mengekstrak runtime internal: " + ex.Message;
                    return null;
                }
                finally
                {
                    if (acquired)
                    {
                        try { mtx.ReleaseMutex(); } catch { }
                    }
                }
            }
        }
    }

    private static string QuoteArgs(string[] args)
    {
        return string.Join(" ", Array.ConvertAll(args, a => "\"" + a.Replace("\"", "\\\"") + "\""));
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool isSelfTest = Array.Exists(args, a => string.Equals(a, "--self-test", StringComparison.OrdinalIgnoreCase));
        bool isBackground = Array.Exists(args, a => string.Equals(a, "--background", StringComparison.OrdinalIgnoreCase));

        bool isAdmin = false;
        try
        {
            using (WindowsIdentity id = WindowsIdentity.GetCurrent())
            {
                isAdmin = new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator);
            }
        }
        catch { isAdmin = false; }

        string selfExe = "";
        try { selfExe = Process.GetCurrentProcess().MainModule.FileName; } catch { }

        if (!isAdmin && !isSelfTest && !isBackground)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = selfExe;
                psi.Arguments = QuoteArgs(args);
                psi.Verb = "runas";
                psi.UseShellExecute = true;
                Process.Start(psi);
            }
            catch
            {
                MessageBoxW(
                    IntPtr.Zero,
                    "IHSANNX1XVELZZXD wajib dijalankan sebagai Administrator agar seluruh fitur optimasi, registry, dan boost berfungsi.",
                    "Akses Administrator Diperlukan",
                    0x00000030
                );
            }
            return 0;
        }

        string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string appDataRoot = ResolveAppDataRoot();
        string baseDir = IsDirectoryWritable(exeDir) ? exeDir : appDataRoot;

        string extractErr;
        string internalDir = EnsureEmbeddedRuntime(appDataRoot, out extractErr);
        if (string.IsNullOrEmpty(internalDir))
        {
            string fallbackInternal = Path.Combine(exeDir, "_internal");
            if (File.Exists(Path.Combine(fallbackInternal, "ihx_host.exe")))
            {
                internalDir = fallbackInternal;
            }
            else
            {
                string errText = !string.IsNullOrEmpty(extractErr)
                    ? extractErr
                    : "Runtime internal tidak ditemukan. Pastikan file IHSANNX1XVELZZXD.exe utuh (tidak terpotong).";
                if (!isSelfTest) MessageBoxW(IntPtr.Zero, errText, "IHSANNX1XVELZZXD - Gagal Menjalankan", 0x00000010);
                else Console.Error.WriteLine(errText);
                return 1;
            }
        }

        // Pastikan ihx_host.exe.config selalu ada di sebelah ihx_host.exe (loadFromRemoteSources + offline tanpa cek CRL)
        string hostExe = Path.Combine(internalDir, "ihx_host.exe");
        string hostCfg = hostExe + ".config";
        try
        {
            if (!File.Exists(hostCfg))
            {
                File.WriteAllText(hostCfg,
                    "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n" +
                    "<configuration>\r\n" +
                    "  <runtime>\r\n" +
                    "    <loadFromRemoteSources enabled=\"true\"/>\r\n" +
                    "    <generatePublisherEvidence enabled=\"false\"/>\r\n" +
                    "  </runtime>\r\n" +
                    "</configuration>\r\n");
            }
            DeleteFileW(hostExe + ":Zone.Identifier");
        }
        catch { }

        ProcessStartInfo hostPsi = new ProcessStartInfo();
        hostPsi.FileName = hostExe;
        hostPsi.Arguments = QuoteArgs(args);
        hostPsi.WorkingDirectory = baseDir;
        hostPsi.UseShellExecute = false;
        hostPsi.EnvironmentVariables["IHSANNX1_APP_DIR"] = baseDir;
        hostPsi.EnvironmentVariables["IHSANNX1_BUNDLE_DIR"] = internalDir;
        if (!string.IsNullOrEmpty(selfExe))
        {
            hostPsi.EnvironmentVariables["IHSANNX1_EXE_PATH"] = selfExe;
        }
        hostPsi.EnvironmentVariables["PYTHONNET_NETFX_CONFIG_FILE"] = hostCfg;
        hostPsi.EnvironmentVariables["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] =
            "--no-proxy-server --disable-background-networking --disable-component-update";

        try
        {
            using (Process p = Process.Start(hostPsi))
            {
                if (p == null) return 1;
                if (isSelfTest)
                {
                    p.WaitForExit();
                    return p.ExitCode;
                }
            }
            return 0;
        }
        catch (Exception ex)
        {
            string msg = "Gagal menjalankan host runtime: " + ex.Message;
            if (!isSelfTest) MessageBoxW(IntPtr.Zero, msg, "IHSANNX1XVELZZXD - Gagal Menjalankan", 0x00000010);
            else Console.Error.WriteLine(msg);
            return 1;
        }
    }
}
