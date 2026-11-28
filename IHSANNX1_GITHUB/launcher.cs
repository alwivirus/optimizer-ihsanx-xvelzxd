using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;

internal static class Program
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string lpPathName);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern void Py_Initialize();

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int PyRun_SimpleString([MarshalAs(UnmanagedType.LPStr)] string command);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern void Py_Finalize();

    [STAThread]
    private static int Main(string[] args)
    {
        bool isAdmin = false;
        try
        {
            using (WindowsIdentity id = WindowsIdentity.GetCurrent())
            {
                isAdmin = new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator);
            }
        }
        catch { isAdmin = false; }

        if (!isAdmin)
        {
            try
            {
                string selfExe = Process.GetCurrentProcess().MainModule.FileName;
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = selfExe;
                psi.Arguments = string.Join(" ", Array.ConvertAll(args, a => "\"" + a.Replace("\"", "\\\"") + "\""));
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

        string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string internalDir = Path.Combine(baseDir, "_internal");
        string backend = Path.Combine(internalDir, "backend.py");

        string dllsDir = Path.Combine(internalDir, "DLLs");
        string libDir = Path.Combine(internalDir, "Lib");

        SetDllDirectory(internalDir);
        Environment.SetEnvironmentVariable("PATH", internalDir + ";" + dllsDir + ";" + Environment.GetEnvironmentVariable("PATH"));
        Environment.SetEnvironmentVariable("PYTHONHOME", internalDir);
        Environment.SetEnvironmentVariable("PYTHONPATH",
            internalDir + ";" + libDir + ";" + dllsDir);
        Environment.SetEnvironmentVariable("IHSANNX1_APP_DIR", baseDir);
        Environment.SetEnvironmentVariable("IHSANNX1_BUNDLE_DIR", internalDir);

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
            "        with open(r'" + logPath.Replace("'", "\\'") + "', 'w', encoding='utf-8') as f:\n" +
            "            f.write(traceback.format_exc())\n" +
            "        raise\n";

        int rc = PyRun_SimpleString(script);
        Py_Finalize();
        return rc;
    }
}
