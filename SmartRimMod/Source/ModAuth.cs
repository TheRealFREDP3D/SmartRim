using System;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;

namespace SmartRimMod
{
    public static class ModAuth
    {
        private static readonly object _lock = new object();
        private static string? _token;

        public static string Token
        {
            get
            {
                lock (_lock)
                {
                    if (_token != null) return _token;
                    string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                    string directory = Path.Combine(home, ".smartrim");
                    Directory.CreateDirectory(directory);
                    string path = Path.Combine(directory, "mod-token.txt");
                    if (File.Exists(path))
                    {
                        string existing = File.ReadAllText(path).Trim();
                        if (existing.Length >= 32)
                        {
                            _token = existing;
                            return _token;
                        }
                    }

                    byte[] bytes = new byte[32];
                    using (var rng = RandomNumberGenerator.Create())
                        rng.GetBytes(bytes);
                    var builder = new StringBuilder(bytes.Length * 2);
                    foreach (byte value in bytes)
                        builder.Append(value.ToString("x2"));
                    string generated = builder.ToString();
                    string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                    File.WriteAllText(tmp, generated);
                    if (File.Exists(path)) File.Replace(tmp, path, null);
                    else File.Move(tmp, path);
                    _token = generated;
                    return _token;
                }
            }
        }

        public static bool IsAuthorized(HttpListenerRequest request)
        {
            string? authorization = request.Headers["Authorization"];
            const string prefix = "Bearer ";
            if (string.IsNullOrEmpty(authorization) ||
                !authorization.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                return false;
            string supplied = authorization.Substring(prefix.Length).Trim();
            return supplied.Length == Token.Length && FixedTimeEquals(supplied, Token);
        }

        private static bool FixedTimeEquals(string left, string right)
        {
            int difference = left.Length ^ right.Length;
            for (int i = 0; i < left.Length && i < right.Length; i++)
                difference |= left[i] ^ right[i];
            return difference == 0;
        }
    }
}
