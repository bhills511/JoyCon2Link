using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("JoyCon2Link Setup")]
[assembly: AssemblyProduct("JoyCon2Link")]
[assembly: AssemblyVersion("0.2.5.0")]
[assembly: AssemblyInformationalVersion("0.2.5")]

internal static class Setup
{
    private const string Product = "JoyCon2Link Preview";
    private const string Build = "0.2.5";
    private const string AppName = "JoyCon2Link.exe";

    [STAThread]
    private static int Main(string[] args)
    {
        bool verify = args.Length == 1 && args[0] == "--verify";
        try
        {
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read))
            {
                if (zip.GetEntry(AppName) == null || zip.GetEntry("_internal/joycon2link.toml") == null)
                    throw new InvalidDataException("The installer payload is incomplete.");

                if (verify)
                {
                    foreach (ZipArchiveEntry entry in zip.Entries)
                    {
                        using (Stream input = entry.Open())
                            input.CopyTo(Stream.Null);
                    }
                    return 0;
                }

                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                string root = Path.Combine(local, "Programs", Product);
                string target = Path.Combine(root, Build + "-grip1");
                if (MessageBox.Show(
                    "Install " + Product + " " + Build + " for this Windows account?\n\n" + target,
                    Product + " Setup", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK)
                    return 0;

                Directory.CreateDirectory(root);
                string pending = Path.Combine(root, ".setup-" + Guid.NewGuid().ToString("N"));
                if (!Directory.Exists(target))
                {
                    Directory.CreateDirectory(pending);
                    try
                    {
                        Extract(zip, pending);
                        Directory.Move(pending, target);
                    }
                    finally
                    {
                        if (Directory.Exists(pending))
                            Directory.Delete(pending, true);
                    }
                }
                else if (!File.Exists(Path.Combine(target, AppName)) ||
                         !File.Exists(Path.Combine(target, "_internal", "joycon2link.toml")))
                {
                    throw new IOException("The existing installation is incomplete. Move its folder aside and run setup again.");
                }

                string settings = Path.Combine(root, "joycon2link.toml");
                if (!File.Exists(settings))
                    File.Copy(Path.Combine(target, "_internal", "joycon2link.toml"), settings);

                string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
                Directory.CreateDirectory(programs);
                Type shellType = Type.GetTypeFromProgID("WScript.Shell", true);
                dynamic shell = Activator.CreateInstance(shellType);
                dynamic shortcut = shell.CreateShortcut(Path.Combine(programs, Product + ".lnk"));
                shortcut.TargetPath = Path.Combine(target, AppName);
                shortcut.Arguments = "--config \"" + settings + "\"";
                shortcut.WorkingDirectory = target;
                shortcut.IconLocation = Path.Combine(target, AppName) + ",0";
                shortcut.Save();
                MessageBox.Show("Installed. Open JoyCon2Link Preview from the Start menu.", Product + " Setup");
                return 0;
            }
        }
        catch (Exception e)
        {
            if (verify)
                Console.Error.WriteLine(e);
            else
                MessageBox.Show(e.Message, Product + " Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static void Extract(ZipArchive zip, string target)
    {
        string prefix = Path.GetFullPath(target) + Path.DirectorySeparatorChar;
        foreach (ZipArchiveEntry entry in zip.Entries)
        {
            string path = Path.GetFullPath(Path.Combine(prefix, entry.FullName));
            if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("An installer file has an invalid path.");
            if (entry.Name.Length == 0)
            {
                Directory.CreateDirectory(path);
                continue;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            using (Stream input = entry.Open())
            using (var output = new FileStream(path, FileMode.CreateNew))
                input.CopyTo(output);
        }
    }
}
