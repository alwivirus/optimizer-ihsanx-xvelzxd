using System;
using System.IO;
using System.Runtime.InteropServices;

internal static class HostProgram
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string lpPathName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryW(string lpLibFileName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool DeleteFileW(string lpFileName);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern void Py_Initialize();

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int PyRun_SimpleString([MarshalAs(UnmanagedType.LPStr)] string command);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern void Py_Finalize();

    private static void UnblockCriticalFiles(string internalDir)
    {
        try
        {
            string[] relPaths = new string[]
            {
                @"pythonnet\runtime\Python.Runtime.dll",
                @"clr_loader\ffi\dlls\amd64\ClrLoader.dll",
                @"clr_loader\ffi\dlls\x86\ClrLoader.dll",
                @"webview\lib\Microsoft.Web.WebView2.Core.dll",
                @"webview\lib\Microsoft.Web.WebView2.WinForms.dll",
                @"webview\lib\runtimes\win-x64\native\WebView2Loader.dll",
                @"webview\lib\runtimes\win-x86\native\WebView2Loader.dll",
                @"assets\UncapEngine.dll"
            };
            foreach (string rel in relPaths)
            {
                string full = Path.Combine(internalDir, rel);
                if (File.Exists(full)) DeleteFileW(full + ":Zone.Identifier");
            }
            foreach (string ext in new string[] { "*.dll", "*.pyd" })
            {
                foreach (string f in Directory.GetFiles(internalDir, ext))
                {
                    DeleteFileW(f + ":Zone.Identifier");
                }
            }
        }
        catch { }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool isSelfTest = Array.Exists(args, a => string.Equals(a, "--self-test", StringComparison.OrdinalIgnoreCase));
        string internalDir = Environment.GetEnvironmentVariable("IHSANNX1_BUNDLE_DIR");
        if (string.IsNullOrEmpty(internalDir) || !Directory.Exists(internalDir))
        {
            internalDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        }
        string baseDir = Environment.GetEnvironmentVariable("IHSANNX1_APP_DIR");
        if (string.IsNullOrEmpty(baseDir))
        {
            baseDir = internalDir;
        }

        string backend = Path.Combine(internalDir, "backend.py");
        string dllsDir = Path.Combine(internalDir, "DLLs");
        string libDir = Path.Combine(internalDir, "Lib");

        UnblockCriticalFiles(internalDir);

        string cfgPath = Path.Combine(internalDir, "ihx_host.exe.config");
        if (File.Exists(cfgPath))
        {
            Environment.SetEnvironmentVariable("PYTHONNET_NETFX_CONFIG_FILE", cfgPath);
        }

        string curArgs = Environment.GetEnvironmentVariable("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS") ?? "";
        if (!curArgs.Contains("--no-proxy-server"))
        {
            Environment.SetEnvironmentVariable(
                "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                (curArgs + " --no-proxy-server --disable-background-networking --disable-component-update").Trim()
            );
        }

        SetDllDirectory(internalDir);
        Environment.SetEnvironmentVariable("PATH", internalDir + ";" + dllsDir + ";" + Environment.GetEnvironmentVariable("PATH"));
        Environment.SetEnvironmentVariable("PYTHONHOME", internalDir);
        Environment.SetEnvironmentVariable("PYTHONPATH", internalDir + ";" + libDir + ";" + dllsDir);
        Environment.SetEnvironmentVariable("IHSANNX1_APP_DIR", baseDir);
        Environment.SetEnvironmentVariable("IHSANNX1_BUNDLE_DIR", internalDir);

        string pyDllPath = Path.Combine(internalDir, "python313.dll");
        if (LoadLibraryW(pyDllPath) == IntPtr.Zero)
        {
            int winErr = Marshal.GetLastWin32Error();
            string msg = "Gagal memuat python313.dll dari " + pyDllPath + " (Win32 error " + winErr + ").";
            if (!isSelfTest) MessageBoxW(IntPtr.Zero, msg, "IHSANNX1XVELZZXD - Gagal Menjalankan", 0x00000010);
            else Console.Error.WriteLine(msg);
            return 1;
        }

        Py_Initialize();
        string argList = "['" + backend.Replace("\\", "\\\\") + "'";
        foreach (string a in args)
        {
            argList += ",'" + a.Replace("\\", "\\\\").Replace("'", "\\'") + "'";
        }
        argList += "]";

        string logPath = Path.Combine(baseDir, "launch_error.log");
        string script =
            "import sys, os, traceback, runpy\n" +
            "try:\n" +
            "    sys.argv = " + argList + "\n" +
            "    sys.path.insert(0, r'" + internalDir.Replace("'", "\\'") + "')\n" +
            "    runpy.run_path(r'" + backend.Replace("'", "\\'") + "', run_name='__main__')\n" +
            "except BaseException as e:\n" +
            "    if isinstance(e, SystemExit) and (e.code is None or e.code == 0):\n" +
            "        pass\n" +
            "    else:\n" +
            "        try:\n" +
            "            with open(r'" + logPath.Replace("'", "\\'") + "', 'w', encoding='utf-8') as f:\n" +
            "                f.write(traceback.format_exc())\n" +
            "        except OSError:\n" +
            "            pass\n" +
            "        raise\n";

        int rc = PyRun_SimpleString(script);
        Py_Finalize();
        if (rc != 0 && !isSelfTest)
        {
            MessageBoxW(
                IntPtr.Zero,
                "IHSANNX1XVELZZXD mengalami kesalahan saat dijalankan.\nDetail error disimpan di:\n" + logPath,
                "IHSANNX1XVELZZXD - Gagal Menjalankan",
                0x00000010
            );
        }
        return rc;
    }
}
