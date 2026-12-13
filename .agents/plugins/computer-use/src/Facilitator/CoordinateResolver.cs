// ============================================================================
// Module 14/16: Facilitator/CoordinateResolver.cs
// Centralized Spatial Coordinate Resolver (v2.5.0 - Pilastro 3):
//  - Percentages ("50%", "25.5%") on x, y, to_x, to_y, from_x, from_y, width, height
//  - Semantic anchors ("center", "top_left", "top_right", "bottom_left",
//    "bottom_right", "top", "bottom", "left", "right"; hyphen/space normalized)
//  - Centralized auto-detection of screen vs window-relative coordinates
//  - Unified crop / region rect normalization ({x,y,width,height} & {left,top,right,bottom})
// ============================================================================
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;

namespace Antigravity.ComputerUse
{
    internal sealed partial class WorkerEngine
    {
        internal static bool TryResolveSemanticAnchorFractions(string rawAnchor, out double fracX, out double fracY)
        {
            fracX = 0.5;
            fracY = 0.5;
            if (string.IsNullOrEmpty(rawAnchor))
            {
                return false;
            }
            string norm = rawAnchor.Trim().ToLowerInvariant().Replace('-', '_').Replace(' ', '_');
            while (norm.IndexOf("__", StringComparison.Ordinal) >= 0)
            {
                norm = norm.Replace("__", "_");
            }
            switch (norm)
            {
                case "center":
                case "middle":
                case "mid":
                    fracX = 0.50;
                    fracY = 0.50;
                    return true;
                case "top_left":
                case "topleft":
                case "nw":
                    fracX = 0.10;
                    fracY = 0.10;
                    return true;
                case "top_right":
                case "topright":
                case "ne":
                    fracX = 0.90;
                    fracY = 0.10;
                    return true;
                case "bottom_left":
                case "bottomleft":
                case "sw":
                    fracX = 0.10;
                    fracY = 0.90;
                    return true;
                case "bottom_right":
                case "bottomright":
                case "se":
                    fracX = 0.90;
                    fracY = 0.90;
                    return true;
                case "top":
                case "top_center":
                case "n":
                    fracX = 0.50;
                    fracY = 0.10;
                    return true;
                case "bottom":
                case "bottom_center":
                case "s":
                    fracX = 0.50;
                    fracY = 0.90;
                    return true;
                case "left":
                case "middle_left":
                case "center_left":
                case "w":
                    fracX = 0.10;
                    fracY = 0.50;
                    return true;
                case "right":
                case "middle_right":
                case "center_right":
                case "e":
                    fracX = 0.90;
                    fracY = 0.50;
                    return true;
                default:
                    return false;
            }
        }

        internal static bool HasSpatialAnchorOrCoordParam(Dictionary<string, object> p)
        {
            if (p == null) return false;
            if ((p.ContainsKey("x") && p.ContainsKey("y") && p["x"] != null && p["y"] != null) ||
                (p.ContainsKey("screen_x") && p.ContainsKey("screen_y") && p["screen_x"] != null && p["screen_y"] != null))
            {
                return true;
            }
            double fx;
            double fy;
            string anchorVal = GetStringParam(p, "anchor", GetStringParam(p, "position", "")).Trim();
            if (anchorVal.Length > 0 && TryResolveSemanticAnchorFractions(anchorVal, out fx, out fy))
            {
                return true;
            }
            if (p.ContainsKey("x") && p["x"] is string && TryResolveSemanticAnchorFractions((string)p["x"], out fx, out fy))
            {
                return true;
            }
            if (p.ContainsKey("y") && p["y"] is string && TryResolveSemanticAnchorFractions((string)p["y"], out fx, out fy))
            {
                return true;
            }
            return false;
        }

        internal static NativeMethods.RECT GetSpatialReferenceRect(IntPtr hwnd)
        {
            NativeMethods.RECT rc;
            if (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd) && NativeMethods.GetWindowRect(hwnd, out rc))
            {
                if ((rc.Right - rc.Left) > 0 && (rc.Bottom - rc.Top) > 0)
                {
                    return rc;
                }
            }
            int sw = NativeMethods.GetSystemMetrics(NativeMethods.SM_CXSCREEN);
            int sh = NativeMethods.GetSystemMetrics(NativeMethods.SM_CYSCREEN);
            if (sw <= 0) sw = NativeMethods.GetSystemMetrics(NativeMethods.SM_CXVIRTUALSCREEN);
            if (sh <= 0) sh = NativeMethods.GetSystemMetrics(NativeMethods.SM_CYVIRTUALSCREEN);
            if (sw <= 0) sw = 1920;
            if (sh <= 0) sh = 1080;

            NativeMethods.RECT screenRc = new NativeMethods.RECT();
            screenRc.Left = 0;
            screenRc.Top = 0;
            screenRc.Right = sw;
            screenRc.Bottom = sh;
            return screenRc;
        }

        internal static bool TryParsePercentString(object raw, out double pct)
        {
            pct = 0.0;
            if (raw == null) return false;
            string s = raw.ToString().Trim();
            if (s.Length < 2 || !s.EndsWith("%", StringComparison.Ordinal))
            {
                return false;
            }
            string numPart = s.Substring(0, s.Length - 1).Trim().Replace(',', '.');
            return double.TryParse(numPart, NumberStyles.Float, CultureInfo.InvariantCulture, out pct);
        }

        internal static bool TryParseCoordScalar(
            object raw,
            int refLength,
            bool isXAxis,
            out int resolvedOffset,
            out bool wasPercent,
            out bool wasAnchor)
        {
            resolvedOffset = 0;
            wasPercent = false;
            wasAnchor = false;
            if (raw == null) return false;

            double pct;
            if (TryParsePercentString(raw, out pct))
            {
                resolvedOffset = (int)Math.Round(refLength * pct / 100.0);
                wasPercent = true;
                return true;
            }

            string s = raw.ToString().Trim();
            if (s.Length == 0) return false;

            double fx;
            double fy;
            if (TryResolveSemanticAnchorFractions(s, out fx, out fy))
            {
                double frac = isXAxis ? fx : fy;
                resolvedOffset = (int)Math.Round(refLength * frac);
                wasAnchor = true;
                return true;
            }

            int iv;
            if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out iv))
            {
                resolvedOffset = iv;
                return true;
            }

            double dv;
            if (double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out dv))
            {
                resolvedOffset = (int)Math.Round(dv);
                return true;
            }
            return false;
        }

        internal static bool TryResolveSpatialPoint(
            Dictionary<string, object> p,
            IntPtr hwnd,
            string[] xKeys,
            string[] yKeys,
            string[] anchorKeys,
            bool allowScreenXYPair,
            bool defaultRelativeToWindow,
            int fallbackRelX,
            int fallbackRelY,
            out int screenX,
            out int screenY,
            out int winX,
            out int winY,
            out bool isScreenInput,
            out bool autoDetectedScreenCoords)
        {
            screenX = 0;
            screenY = 0;
            winX = 0;
            winY = 0;
            isScreenInput = false;
            autoDetectedScreenCoords = false;

            NativeMethods.RECT refRect = GetSpatialReferenceRect(hwnd);
            bool hasValidWindow = (hwnd != IntPtr.Zero && NativeMethods.IsWindow(hwnd));
            int refW = Math.Max(1, refRect.Right - refRect.Left);
            int refH = Math.Max(1, refRect.Bottom - refRect.Top);

            string coordMode = GetStringParam(p, "coord_mode", "").Trim().ToLowerInvariant();
            bool hasExplicitCoordMode = coordMode.Length > 0;
            bool hasExplicitIsScreen = p != null && p.ContainsKey("is_screen_coords") && p["is_screen_coords"] != null;
            bool hasExplicitRel = p != null && p.ContainsKey("relative_to_window") && p["relative_to_window"] != null;

            bool explicitScreenMode =
                coordMode == "screen" ||
                (hasExplicitIsScreen && GetBoolParam(p, "is_screen_coords", false));
            bool explicitWindowMode =
                coordMode == "window" ||
                coordMode == "relative" ||
                (hasExplicitIsScreen && !GetBoolParam(p, "is_screen_coords", true)) ||
                (hasExplicitRel && GetBoolParam(p, "relative_to_window", false));

            if (hasExplicitRel && !GetBoolParam(p, "relative_to_window", true))
            {
                explicitScreenMode = true;
            }

            object rawX = FindFirstNonNullParam(p, xKeys);
            object rawY = FindFirstNonNullParam(p, yKeys);
            bool hasXY = (rawX != null && rawY != null);

            object rawScrX = allowScreenXYPair ? FindFirstNonNullParam(p, new string[] { "screen_x" }) : null;
            object rawScrY = allowScreenXYPair ? FindFirstNonNullParam(p, new string[] { "screen_y" }) : null;
            bool hasScrXY = (rawScrX != null && rawScrY != null);

            string anchorStr = "";
            if (anchorKeys != null)
            {
                object rawAnchor = FindFirstNonNullParam(p, anchorKeys);
                if (rawAnchor != null)
                {
                    anchorStr = rawAnchor.ToString().Trim();
                }
            }

            // Case 1: Single anchor string passed in anchor/position OR directly inside x (without numeric y)
            double ancFx;
            double ancFy;
            if (!hasXY && !hasScrXY)
            {
                if (anchorStr.Length > 0 && TryResolveSemanticAnchorFractions(anchorStr, out ancFx, out ancFy))
                {
                    winX = (int)Math.Round(refW * ancFx);
                    winY = (int)Math.Round(refH * ancFy);
                    screenX = refRect.Left + winX;
                    screenY = refRect.Top + winY;
                    isScreenInput = !hasValidWindow;
                    return true;
                }
                if (rawX != null && TryResolveSemanticAnchorFractions(rawX.ToString(), out ancFx, out ancFy))
                {
                    winX = (int)Math.Round(refW * ancFx);
                    winY = (int)Math.Round(refH * ancFy);
                    screenX = refRect.Left + winX;
                    screenY = refRect.Top + winY;
                    isScreenInput = !hasValidWindow;
                    return true;
                }
                if (rawY != null && TryResolveSemanticAnchorFractions(rawY.ToString(), out ancFx, out ancFy))
                {
                    winX = (int)Math.Round(refW * ancFx);
                    winY = (int)Math.Round(refH * ancFy);
                    screenX = refRect.Left + winX;
                    screenY = refRect.Top + winY;
                    isScreenInput = !hasValidWindow;
                    return true;
                }

                // Fallback point if caller wants default coordinates (e.g. mouse_wheel / drag_and_drop)
                if (fallbackRelX != int.MinValue && fallbackRelY != int.MinValue)
                {
                    winX = fallbackRelX;
                    winY = fallbackRelY;
                    screenX = refRect.Left + winX;
                    screenY = refRect.Top + winY;
                    isScreenInput = !hasValidWindow;
                    return true;
                }
                return false;
            }

            // Case 2: explicit screen_x / screen_y pair (when x/y absent or explicit screen mode)
            if (hasScrXY && (!hasXY || explicitScreenMode))
            {
                NativeMethods.RECT screenBase = GetSpatialReferenceRect(IntPtr.Zero);
                int scrW = Math.Max(1, screenBase.Right - screenBase.Left);
                int scrH = Math.Max(1, screenBase.Bottom - screenBase.Top);
                int sx;
                int sy;
                bool pxPct;
                bool pyPct;
                bool pxAnc;
                bool pyAnc;
                if (!TryParseCoordScalar(rawScrX, scrW, true, out sx, out pxPct, out pxAnc) ||
                    !TryParseCoordScalar(rawScrY, scrH, false, out sy, out pyPct, out pyAnc))
                {
                    return false;
                }
                screenX = sx;
                screenY = sy;
                winX = hasValidWindow ? (screenX - refRect.Left) : screenX;
                winY = hasValidWindow ? (screenY - refRect.Top) : screenY;
                isScreenInput = true;
                return true;
            }

            // Case 3: x / y pair (may contain percentages, semantic anchors, or integers)
            int valX;
            int valY;
            bool xWasPct;
            bool yWasPct;
            bool xWasAnc;
            bool yWasAnc;
            NativeMethods.RECT axisRef = (explicitScreenMode || !hasValidWindow) ? GetSpatialReferenceRect(IntPtr.Zero) : refRect;
            int axisRefW = Math.Max(1, axisRef.Right - axisRef.Left);
            int axisRefH = Math.Max(1, axisRef.Bottom - axisRef.Top);

            if (!TryParseCoordScalar(rawX, axisRefW, true, out valX, out xWasPct, out xWasAnc) ||
                !TryParseCoordScalar(rawY, axisRefH, false, out valY, out yWasPct, out yWasAnc))
            {
                return false;
            }

            bool anyRelativeSymbolic = xWasPct || yWasPct || xWasAnc || yWasAnc;
            if (anyRelativeSymbolic)
            {
                if (explicitScreenMode || !hasValidWindow)
                {
                    screenX = axisRef.Left + valX;
                    screenY = axisRef.Top + valY;
                    winX = hasValidWindow ? (screenX - refRect.Left) : screenX;
                    winY = hasValidWindow ? (screenY - refRect.Top) : screenY;
                    isScreenInput = true;
                }
                else
                {
                    winX = valX;
                    winY = valY;
                    screenX = refRect.Left + winX;
                    screenY = refRect.Top + winY;
                    isScreenInput = false;
                }
                return true;
            }

            bool treatAsScreen;
            if (explicitScreenMode)
            {
                treatAsScreen = true;
            }
            else if (explicitWindowMode)
            {
                treatAsScreen = false;
            }
            else
            {
                treatAsScreen = !defaultRelativeToWindow || !hasValidWindow;
            }

            if (!treatAsScreen && hasValidWindow && !hasExplicitIsScreen && !hasExplicitRel && !hasExplicitCoordMode)
            {
                if (ShouldAutoTreatPointAsScreen(refRect, valX, valY))
                {
                    treatAsScreen = true;
                    autoDetectedScreenCoords = true;
                }
            }

            if (treatAsScreen)
            {
                screenX = valX;
                screenY = valY;
                winX = hasValidWindow ? (screenX - refRect.Left) : screenX;
                winY = hasValidWindow ? (screenY - refRect.Top) : screenY;
                isScreenInput = true;
            }
            else
            {
                winX = valX;
                winY = valY;
                screenX = refRect.Left + winX;
                screenY = refRect.Top + winY;
                isScreenInput = false;
            }
            return true;
        }

        internal static bool TryResolveSpatialRect(
            object rawRect,
            int refW,
            int refH,
            out int rx,
            out int ry,
            out int rw,
            out int rh)
        {
            rx = 0;
            ry = 0;
            rw = 0;
            rh = 0;
            if (rawRect == null) return false;

            int safeW = Math.Max(1, refW);
            int safeH = Math.Max(1, refH);

            Dictionary<string, object> dict = AsStringDict(rawRect);
            if (dict != null)
            {
                object rawX = FindFirstNonNullParam(dict, new string[] { "x", "left" });
                object rawY = FindFirstNonNullParam(dict, new string[] { "y", "top" });
                object rawW = FindFirstNonNullParam(dict, new string[] { "width", "w" });
                object rawH = FindFirstNonNullParam(dict, new string[] { "height", "h" });
                object rawR = FindFirstNonNullParam(dict, new string[] { "right" });
                object rawB = FindFirstNonNullParam(dict, new string[] { "bottom" });

                bool dummyPct;
                bool dummyAnc;
                if (rawX == null || rawY == null)
                {
                    return false;
                }
                if (!TryParseCoordScalar(rawX, safeW, true, out rx, out dummyPct, out dummyAnc) ||
                    !TryParseCoordScalar(rawY, safeH, false, out ry, out dummyPct, out dummyAnc))
                {
                    return false;
                }

                if (rawW != null && rawH != null)
                {
                    if (!TryParseCoordScalar(rawW, safeW, true, out rw, out dummyPct, out dummyAnc) ||
                        !TryParseCoordScalar(rawH, safeH, false, out rh, out dummyPct, out dummyAnc))
                    {
                        return false;
                    }
                    return true;
                }

                if (rawR != null && rawB != null)
                {
                    int rightVal;
                    int bottomVal;
                    if (!TryParseCoordScalar(rawR, safeW, true, out rightVal, out dummyPct, out dummyAnc) ||
                        !TryParseCoordScalar(rawB, safeH, false, out bottomVal, out dummyPct, out dummyAnc))
                    {
                        return false;
                    }
                    rw = rightVal - rx;
                    rh = bottomVal - ry;
                    return true;
                }
                return false;
            }

            string s = rawRect as string;
            if (!string.IsNullOrEmpty(s))
            {
                string[] parts = s.Split(',');
                if (parts.Length == 4)
                {
                    bool dummyPct;
                    bool dummyAnc;
                    if (TryParseCoordScalar(parts[0], safeW, true, out rx, out dummyPct, out dummyAnc) &&
                        TryParseCoordScalar(parts[1], safeH, false, out ry, out dummyPct, out dummyAnc) &&
                        TryParseCoordScalar(parts[2], safeW, true, out rw, out dummyPct, out dummyAnc) &&
                        TryParseCoordScalar(parts[3], safeH, false, out rh, out dummyPct, out dummyAnc))
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        internal static List<NativeMethods.POINT> ResolveSpatialPointsList(
            Dictionary<string, object> p,
            NativeMethods.RECT winRect,
            bool hasExplicitIsScreen,
            ref bool isScreen,
            out bool autoDetectedScreen)
        {
            autoDetectedScreen = false;
            List<NativeMethods.POINT> screenPts = new List<NativeMethods.POINT>();
            if (p == null || !p.ContainsKey("points") || p["points"] == null)
            {
                return screenPts;
            }
            ArrayList rawPts = AsArrayList(p["points"]);
            if (rawPts == null || rawPts.Count == 0)
            {
                return screenPts;
            }

            int winW = Math.Max(1, winRect.Right - winRect.Left);
            int winH = Math.Max(1, winRect.Bottom - winRect.Top);

            List<int> xs = new List<int>(rawPts.Count);
            List<int> ys = new List<int>(rawPts.Count);
            List<bool> isSymbolic = new List<bool>(rawPts.Count);

            for (int i = 0; i < rawPts.Count; i++)
            {
                object item = rawPts[i];
                if (item == null) continue;
                object rxObj = null;
                object ryObj = null;
                Dictionary<string, object> dict = AsStringDict(item);
                if (dict != null)
                {
                    if (dict.ContainsKey("anchor") && dict["anchor"] != null)
                    {
                        rxObj = dict["anchor"];
                        ryObj = dict["anchor"];
                    }
                    else
                    {
                        rxObj = FindFirstNonNullParam(dict, new string[] { "x" });
                        ryObj = FindFirstNonNullParam(dict, new string[] { "y" });
                    }
                }
                else
                {
                    ArrayList pair = AsArrayList(item);
                    if (pair != null && pair.Count >= 2)
                    {
                        rxObj = pair[0];
                        ryObj = pair[1];
                    }
                }
                if (rxObj == null || ryObj == null) continue;

                int px;
                int py;
                bool xPct;
                bool yPct;
                bool xAnc;
                bool yAnc;
                if (TryParseCoordScalar(rxObj, winW, true, out px, out xPct, out xAnc) &&
                    TryParseCoordScalar(ryObj, winH, false, out py, out yPct, out yAnc))
                {
                    xs.Add(px);
                    ys.Add(py);
                    isSymbolic.Add(xPct || yPct || xAnc || yAnc);
                }
            }

            if (!hasExplicitIsScreen && !isScreen)
            {
                for (int i = 0; i < xs.Count; i++)
                {
                    if (!isSymbolic[i] && ShouldAutoTreatPointAsScreen(winRect, xs[i], ys[i]))
                    {
                        isScreen = true;
                        autoDetectedScreen = true;
                        break;
                    }
                }
            }

            for (int i = 0; i < xs.Count; i++)
            {
                NativeMethods.POINT sp = new NativeMethods.POINT();
                if (isScreen && !isSymbolic[i])
                {
                    sp.X = xs[i];
                    sp.Y = ys[i];
                }
                else
                {
                    sp.X = winRect.Left + xs[i];
                    sp.Y = winRect.Top + ys[i];
                }
                screenPts.Add(sp);
            }
            return screenPts;
        }

        private static object FindFirstNonNullParam(Dictionary<string, object> p, string[] keys)
        {
            if (p == null || keys == null) return null;
            for (int i = 0; i < keys.Length; i++)
            {
                string k = keys[i];
                if (!string.IsNullOrEmpty(k) && p.ContainsKey(k) && p[k] != null)
                {
                    string s = p[k].ToString().Trim();
                    if (s.Length > 0)
                    {
                        return p[k];
                    }
                }
            }
            return null;
        }
    }
}
