// ============================================================================
// Module 15/16: Facilitator/UiElementCascadeResolver.cs
// Bilingual IT <-> EN Selector Dictionary & Deterministic Cascade (< 15ms) (v2.5.0 - Pilastro 6):
//  - Case-insensitive + diacritic-normalized text comparison (FormD)
//  - Natural IT/EN target prefix stripping (tasto, pulsante, button, bottone, btn, campo, field, menu, voce, icona, tab, scheda)
//  - Bidirectional IT <-> EN exact UI label dictionary with multi-synonym support
//  - Integrated across FindSingleElementBySelectors, HandleFind, expect, wait_el,
//    TryFacilitatorAutoResolveRef and BuildDidYouMeanCandidates
// ============================================================================
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Antigravity.ComputerUse
{
    internal sealed partial class WorkerEngine
    {
        private static readonly string[] CascadeNaturalTargetPrefixes = new string[]
        {
            "tasto ",
            "pulsante ",
            "button ",
            "bottone ",
            "btn ",
            "campo ",
            "field ",
            "menu ",
            "voce ",
            "icona ",
            "tab ",
            "scheda "
        };

        private static readonly Dictionary<string, List<string>> BilingualUiMap = BuildBilingualUiMap();

        private static Dictionary<string, List<string>> BuildBilingualUiMap()
        {
            Dictionary<string, List<string>> map = new Dictionary<string, List<string>>(StringComparer.Ordinal);
            string[,] pairs = new string[,]
            {
                { "Save", "Salva" },
                { "Save As", "Salva con nome" },
                { "Don't save", "Non salvare" },
                { "Dont save", "Non salvare" },
                { "Cancel", "Annulla" },
                { "Open", "Apri" },
                { "Close", "Chiudi" },
                { "Delete", "Elimina" },
                { "Rename", "Rinomina" },
                { "Replace", "Sostituisci" },
                { "Replace All", "Sostituisci tutto" },
                { "Find", "Trova" },
                { "File name", "Nome file" },
                { "Yes", "Si" },
                { "Apply", "Applica" },
                { "New", "Nuovo" },
                { "Folder", "Cartella" },
                { "Copy", "Copia" },
                { "Paste", "Incolla" },
                { "Cut", "Taglia" },
                { "Undo", "Annulla" },
                { "Redo", "Ripeti" },
                { "Equals", "Uguale" },
                { "Plus", "Piu" },
                { "Minus", "Meno" },
                { "Multiply", "Moltiplica" },
                { "Divide", "Dividi" },
                { "Clear", "Cancella" },
                { "Next", "Avanti" },
                { "Back", "Indietro" },
                { "Print", "Stampa" },
                { "Properties", "Proprieta" },
                { "Options", "Opzioni" },
                { "Settings", "Impostazioni" },
                { "Help", "Guida" },
                { "Search", "Cerca" },
                { "Text", "Testo" },
                { "Edit", "Modifica" },
                { "View", "Visualizza" },
                { "Select All", "Seleziona tutto" }
            };

            int rowCount = pairs.GetLength(0);
            for (int i = 0; i < rowCount; i++)
            {
                string a = NormalizeSearchText(pairs[i, 0]);
                string b = NormalizeSearchText(pairs[i, 1]);
                AddBilingualMapping(map, a, b);
                AddBilingualMapping(map, b, a);
            }
            return map;
        }

        private static void AddBilingualMapping(Dictionary<string, List<string>> map, string fromKey, string toVal)
        {
            if (string.IsNullOrEmpty(fromKey) || string.IsNullOrEmpty(toVal)) return;
            List<string> list;
            if (!map.TryGetValue(fromKey, out list))
            {
                list = new List<string>(2);
                map[fromKey] = list;
            }
            if (!list.Contains(toVal))
            {
                list.Add(toVal);
            }
        }

        internal static string NormalizeSearchText(string s)
        {
            if (string.IsNullOrEmpty(s)) return "";
            string decomposed = s.Trim().Normalize(NormalizationForm.FormD);
            StringBuilder sb = new StringBuilder(decomposed.Length);
            bool prevSpace = false;
            for (int i = 0; i < decomposed.Length; i++)
            {
                char c = decomposed[i];
                UnicodeCategory uc = CharUnicodeInfo.GetUnicodeCategory(c);
                if (uc == UnicodeCategory.NonSpacingMark)
                {
                    continue;
                }
                if (char.IsWhiteSpace(c))
                {
                    if (!prevSpace && sb.Length > 0)
                    {
                        sb.Append(' ');
                        prevSpace = true;
                    }
                }
                else
                {
                    sb.Append(char.ToLowerInvariant(c));
                    prevSpace = false;
                }
            }
            return sb.ToString().Trim().Normalize(NormalizationForm.FormC);
        }

        internal static string StripNaturalTargetPrefix(string normalizedLower)
        {
            if (string.IsNullOrEmpty(normalizedLower)) return "";
            string cur = normalizedLower.Trim();
            for (int i = 0; i < CascadeNaturalTargetPrefixes.Length; i++)
            {
                string pref = CascadeNaturalTargetPrefixes[i];
                if (cur.StartsWith(pref, StringComparison.Ordinal) && cur.Length > pref.Length)
                {
                    return cur.Substring(pref.Length).Trim();
                }
            }
            return cur;
        }

        internal static List<string> ExpandBilingualSearchTerms(string query)
        {
            List<string> terms = new List<string>(4);
            if (string.IsNullOrWhiteSpace(query))
            {
                return terms;
            }

            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            string norm = NormalizeSearchText(query);
            if (norm.Length > 0 && seen.Add(norm))
            {
                terms.Add(norm);
            }

            string spacedNorm = norm.IndexOf('_') >= 0 ? NormalizeSearchText(norm.Replace('_', ' ')) : norm;
            if (spacedNorm.Length > 0 && seen.Add(spacedNorm))
            {
                terms.Add(spacedNorm);
            }

            string stripped = StripNaturalTargetPrefix(spacedNorm);
            if (stripped.Length > 0 && seen.Add(stripped))
            {
                terms.Add(stripped);
            }

            // Look up exact bilingual translations for norm, spacedNorm, and stripped
            string[] lookupKeys = new string[] { norm, spacedNorm, stripped };
            for (int li = 0; li < lookupKeys.Length; li++)
            {
                string lk = lookupKeys[li];
                if (string.IsNullOrEmpty(lk)) continue;
                List<string> translations;
                if (BilingualUiMap.TryGetValue(lk, out translations))
                {
                    for (int ti = 0; ti < translations.Count; ti++)
                    {
                        string tr = translations[ti];
                        if (!string.IsNullOrEmpty(tr) && seen.Add(tr))
                        {
                            terms.Add(tr);
                        }
                    }
                }
                // Also support apostrophe-less variant (e.g. "don't save" <-> "dont save")
                if (lk.IndexOf('\'') >= 0)
                {
                    string noApos = lk.Replace("'", "");
                    if (BilingualUiMap.TryGetValue(noApos, out translations))
                    {
                        for (int ti = 0; ti < translations.Count; ti++)
                        {
                            string tr = translations[ti];
                            if (!string.IsNullOrEmpty(tr) && seen.Add(tr))
                            {
                                terms.Add(tr);
                            }
                        }
                    }
                }
            }

            return terms;
        }

        internal static int ScoreElementNameCascade(
            string candidateName,
            string originalNorm,
            string strippedNorm,
            List<string> bilingualTerms,
            out int matchTier)
        {
            matchTier = 99;
            if (string.IsNullOrEmpty(candidateName))
            {
                return 0;
            }

            string normEl = NormalizeSearchText(candidateName);
            if (normEl.Length == 0) return 0;

            // Tier 0: Exact or substring match on original normalized term
            if (!string.IsNullOrEmpty(originalNorm))
            {
                if (string.Equals(normEl, originalNorm, StringComparison.Ordinal))
                {
                    matchTier = 0;
                    return 1000;
                }
                if (normEl.IndexOf(originalNorm, StringComparison.Ordinal) >= 0)
                {
                    matchTier = 0;
                    return 100;
                }
            }

            // Tier 1: Stripped natural IT/EN prefix match
            if (!string.IsNullOrEmpty(strippedNorm) && !string.Equals(strippedNorm, originalNorm, StringComparison.Ordinal))
            {
                if (string.Equals(normEl, strippedNorm, StringComparison.Ordinal))
                {
                    matchTier = 1;
                    return 900;
                }
                if (normEl.IndexOf(strippedNorm, StringComparison.Ordinal) >= 0)
                {
                    matchTier = 1;
                    return 90;
                }
            }

            // Tier 2: Bilingual IT <-> EN translation match
            if (bilingualTerms != null)
            {
                for (int i = 0; i < bilingualTerms.Count; i++)
                {
                    string bt = bilingualTerms[i];
                    if (string.IsNullOrEmpty(bt)) continue;
                    if (string.Equals(bt, originalNorm, StringComparison.Ordinal) ||
                        string.Equals(bt, strippedNorm, StringComparison.Ordinal))
                    {
                        continue;
                    }
                    if (string.Equals(normEl, bt, StringComparison.Ordinal))
                    {
                        matchTier = 2;
                        return 800;
                    }
                    // For very short words like "si" / "yes", avoid noisy substring hits inside unrelated long words
                    if (bt.Length >= 3 && normEl.IndexOf(bt, StringComparison.Ordinal) >= 0)
                    {
                        matchTier = 2;
                        return 80;
                    }
                }
            }

            return 0;
        }

        internal static bool MatchesCascadeSingleTerm(string candidateText, string query)
        {
            if (string.IsNullOrEmpty(query)) return true;
            if (string.IsNullOrEmpty(candidateText)) return false;

            string normOrig = NormalizeSearchText(query);
            string stripped = StripNaturalTargetPrefix(normOrig);
            List<string> terms = ExpandBilingualSearchTerms(query);
            int tier;
            return ScoreElementNameCascade(candidateText, normOrig, stripped, terms, out tier) > 0;
        }
    }
}
