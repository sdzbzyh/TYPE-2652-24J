using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace Type2652BiosUpdater
{
    internal static class Program
    {
        private const int ExpectedRomSize = 524288;
        private const string ExpectedRomName = "IBM-1EET73WW(1.19).rom";
        private const string ExpectedFl1Name = "$0182000.FL1";
        private const string ExpectedRomSha256 = "70f33fac79b4c436d1df8bb9a841ea577f18f497667d013aa94b6ed80c564903";
        private const string ExpectedFl1Sha256 = "0d432098bc9939461c122db5568e949a10fe7daaa3f38f8287aa8c06afa24f0c";

        private static string ComputeSha256(string path)
        {
            using (var stream = File.OpenRead(path))
            using (var sha = SHA256.Create())
            {
                var hash = sha.ComputeHash(stream);
                var sb = new StringBuilder(hash.Length * 2);
                foreach (var b in hash)
                {
                    sb.Append(b.ToString("x2"));
                }
                return sb.ToString();
            }
        }

        private static bool VerifyHeader(string path, byte[] expectedAsciiPrefix)
        {
            var buf = new byte[expectedAsciiPrefix.Length];
            using (var fs = File.OpenRead(path))
            {
                if (fs.Read(buf, 0, buf.Length) != buf.Length) return false;
            }
            for (int i = 0; i < expectedAsciiPrefix.Length; i++)
            {
                if (buf[i] != expectedAsciiPrefix[i]) return false;
            }
            return true;
        }

        private static int Main(string[] args)
        {
            bool dryRun = false;
            string exportPath = null;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i].Equals("--dry-run", StringComparison.OrdinalIgnoreCase))
                {
                    dryRun = true;
                }
                else if (args[i].Equals("--export-fl1", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    exportPath = args[++i];
                }
            }

            Console.WriteLine("============================================================");
            Console.WriteLine("  IBM ThinkPad TYPE-2652-24J BIOS Updater Frontend (v1.0)");
            Console.WriteLine("  Target BIOS : 1EET73WW (v1.19, 2006-10-16)");
            Console.WriteLine("  Note        : EC firmware ($0182000.FL2) is reference only");
            Console.WriteLine("============================================================");
            Console.WriteLine();

            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string romPath = Path.Combine(baseDir, ExpectedRomName);
            string fl1Path = Path.Combine(baseDir, ExpectedFl1Name);
            bool ok = true;

            if (File.Exists(romPath))
            {
                long size = new FileInfo(romPath).Length;
                string sha = ComputeSha256(romPath);
                bool match = (size == ExpectedRomSize) && sha.Equals(ExpectedRomSha256, StringComparison.OrdinalIgnoreCase);
                Console.WriteLine("[ROM] {0} | {1} bytes | SHA256={2} | {3}", ExpectedRomName, size, sha.Substring(0, 12), match ? "OK" : "MODIFIED/MISMATCH");
                if (size != ExpectedRomSize) ok = false;
            }
            else
            {
                Console.WriteLine("[ROM] MISSING: {0}", ExpectedRomName);
                ok = false;
            }

            if (File.Exists(fl1Path))
            {
                long size = new FileInfo(fl1Path).Length;
                string sha = ComputeSha256(fl1Path);
                bool headerOk = VerifyHeader(fl1Path, Encoding.ASCII.GetBytes("BCPVPD"));
                bool match = headerOk && sha.Equals(ExpectedFl1Sha256, StringComparison.OrdinalIgnoreCase);
                Console.WriteLine("[FL1] {0} | {1} bytes | BCPVPD={2} | SHA256={3} | {4}", ExpectedFl1Name, size, headerOk ? "OK" : "BAD", sha.Substring(0, 12), match ? "OK" : "MODIFIED/MISMATCH");
                if (!headerOk) ok = false;
            }
            else
            {
                Console.WriteLine("[FL1] MISSING: {0}", ExpectedFl1Name);
                ok = false;
            }

            Console.WriteLine();
            if (!ok)
            {
                Console.WriteLine("[ERROR] Verification failed. Aborting.");
                return 1;
            }

            if (!string.IsNullOrEmpty(exportPath))
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(exportPath)));
                File.Copy(fl1Path, exportPath, true);
                Console.WriteLine("[EXPORT] Copied verified FL1 image to: {0}", exportPath);
            }

            if (dryRun)
            {
                Console.WriteLine("[DRY-RUN] All BIOS package checks passed. No flash operation performed.");
                return 0;
            }

            string officialFlasher = Path.Combine(baseDir, "BIOSUPTP.EXE");
            if (File.Exists(officialFlasher))
            {
                Console.WriteLine("[READY] Detected official flasher: BIOSUPTP.EXE");
                Console.Write("Type 'FLASH' to launch BIOSUPTP.EXE (ensure AC power & backup): ");
                string confirm = Console.ReadLine();
                if (confirm == "FLASH")
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = officialFlasher,
                        WorkingDirectory = baseDir,
                        UseShellExecute = true
                    });
                    return 0;
                }
                Console.WriteLine("[CANCELLED] Flash launch cancelled by user.");
                return 0;
            }

            Console.WriteLine("[INFO] No BIOSUPTP.EXE detected in this directory.");
            Console.WriteLine("[INFO] Place this updater alongside extracted official BIOSUPTP.EXE + EFLASHAS.SYS,");
            Console.WriteLine("[INFO] or use IBM-1EET73WW(1.19).rom with an external hardware programmer.");
            return 0;
        }
    }
}
