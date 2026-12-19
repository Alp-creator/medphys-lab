using System.Collections.Generic;
using UnityEngine;

namespace MedPhys.Core
{
    /// <summary>
    /// Progress recorded by automated screenshot runs belongs to a disposable profile.
    /// Normal sessions use the existing PlayerPrefs keys, including those from 1.1.
    /// </summary>
    internal static class ProgressPrefs
    {
        static readonly Dictionary<string, int> Numbers = new Dictionary<string, int>();
        static readonly Dictionary<string, string> Strings = new Dictionary<string, string>();
        static readonly bool Preview = App.Flag("-mpShot");

        public static int GetInt(string key, int fallback = 0) => !Preview ? PlayerPrefs.GetInt(key, fallback)
            : Numbers.TryGetValue(key, out int n) ? n : fallback;
        public static string GetString(string key, string fallback) => !Preview ? PlayerPrefs.GetString(key, fallback)
            : Strings.TryGetValue(key, out string s) ? s : fallback;

        public static void SetInt(string key, int value)
        {
            if (Preview) Numbers[key] = value;
            else PlayerPrefs.SetInt(key, value);
        }

        public static void SetString(string key, string value)
        {
            if (Preview) Strings[key] = value;
            else PlayerPrefs.SetString(key, value);
        }

        public static void DeleteKey(string key)
        {
            if (!Preview) PlayerPrefs.DeleteKey(key);
            else { Numbers.Remove(key); Strings.Remove(key); }
        }

        public static void Save() { if (!Preview) PlayerPrefs.Save(); }
    }
}
