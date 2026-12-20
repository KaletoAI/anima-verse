using System;
using System.Globalization;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// The section view's picture (inside <see cref="SectionViewWindow"/>'s 2D viewport): the shapes of one
/// <see cref="SectionScene"/> mapped through a <see cref="SectionViewBox"/> into the picture above the strip, a scale bar,
/// and the strip with the depth bar and the stretch readout. Nothing here decides geometry — the scene is finished.
/// </summary>
public sealed partial class SectionCanvas : Control
{
    private static readonly Color Background = new("15131a");
    private static readonly Color StripBackground = new("1b1820");
    private static readonly Color Track = new("2c2833");
    private static readonly Color BarFill = new("e7a69c");
    private static readonly Color Muted = new("8f879b");
    private static readonly Color Text = new("cfc8d8");
    private static readonly Color StretchLow = new("8fb39a");
    private static readonly Color StretchHigh = new("e0705a");

    private SectionScene? _scene;
    private SectionViewBox _view;
    private Texture2D? _backdrop;
    private SectionBackdropShot? _backdropShot;
    /// <summary>The backdrop drawn behind every shape (null: none), anchored on its shot's rectangle in drawing metres.</summary>
    public Texture2D? Backdrop => _backdrop;

    /// <summary>Set the still picture drawn behind the drawing (or none) and the drawing-metre rectangle it covers.</summary>
    public void SetBackdrop(Texture2D? texture, SectionBackdropShot? shot)
    {
        if (ReferenceEquals(_backdrop, texture) && Nullable.Equals(_backdropShot, shot)) return;
        _backdrop = texture;
        _backdropShot = shot;
        QueueRedraw();
    }

    /// <summary>Filled shapes the last draw could not triangulate.</summary>
    public int Skipped { get; private set; }

    /// <summary>Draw <paramref name="scene"/> through <paramref name="view"/> (null: only the background).</summary>
    public void Set(SectionScene? scene, SectionViewBox view)
    {
        _scene = scene;
        _view = view;
        QueueRedraw();
    }

    public override void _Draw()
    {
        float w = SectionViewWindow.WindowWidth, h = SectionViewWindow.ViewportHeight, ph = SectionViewWindow.PictureHeight;
        DrawRect(new Rect2(0, 0, w, h), Background);
        Skipped = 0;
        if (_scene is not { } scene || !(_view.Scale > 0)) return;

        // The backdrop first, under every shape: its rectangle is fixed in the drawing's (the channel's) frame, so it
        // moves and zooms with the drawing; the strip drawn last covers whatever reaches below the picture.
        if (_backdrop is { } tex && IsInstanceValid(tex) && _backdropShot is { } shot)
        {
            var (x0, y0) = SectionView.ToPixels(new S2(shot.MinX, shot.MaxY), _view, w, ph);
            var (x1, y1) = SectionView.ToPixels(new S2(shot.MaxX, shot.MinY), _view, w, ph);
            DrawTextureRect(tex, new Rect2((float)x0, (float)y0, (float)(x1 - x0), (float)(y1 - y0)), false);
        }

        foreach (var shape in scene.Shapes)
        {
            int n = shape.Points.Count;
            if (n < 2) continue;
            var pts = new Vector2[n];
            for (int i = 0; i < n; i++)
            {
                var (x, y) = SectionView.ToPixels(shape.Points[i], _view, w, ph);
                pts[i] = new Vector2((float)x, (float)y);
            }
            if (shape.Filled)
            {
                if (n < 3 || Geometry2D.TriangulatePolygon(pts).Length == 0)
                {
                    Skipped++;
                    continue;
                }
                var cols = new Color[n];
                for (int i = 0; i < n; i++) cols[i] = ToColor(shape.Colors[Math.Min(i, shape.Colors.Count - 1)]);
                DrawPolygon(pts, cols);
            }
            else
            {
                var line = shape.Closed ? Closed(pts) : pts;
                float width = (float)Math.Max(0.5, shape.Width);
                if (shape.Colors.Count >= n)
                {
                    // Per point (a stretch colour, the part's fade at its root): the closing point repeats the first.
                    var cols = new Color[line.Length];
                    for (int i = 0; i < line.Length; i++) cols[i] = ToColor(shape.Colors[i % n]);
                    DrawPolylineColors(line, cols, width, true);
                }
                else DrawPolyline(line, ToColor(shape.Colors[0]), width, true);
            }
        }

        DrawScaleBar(w);
        DrawStrip(scene, w, h, ph);
    }

    /// <summary>A bar of 1, 2 or 5 cm (the largest of them under a quarter of the width) at the picture's top right.</summary>
    private void DrawScaleBar(float w)
    {
        double cm = 0.01 * _view.Scale;
        double pick = 1;
        foreach (double c in new[] { 1.0, 2.0, 5.0, 10.0 })
            if (c * cm <= w * 0.25) pick = c;
        float len = (float)(pick * cm), x1 = w - 14, x0 = x1 - len, y = 22;
        DrawLine(new Vector2(x0, y), new Vector2(x1, y), Muted, 1.5f, true);
        DrawLine(new Vector2(x0, y - 4), new Vector2(x0, y + 4), Muted, 1.5f, true);
        DrawLine(new Vector2(x1, y - 4), new Vector2(x1, y + 4), Muted, 1.5f, true);
        var font = ThemeDB.FallbackFont;
        string label = pick.ToString(CultureInfo.InvariantCulture) + " cm";
        DrawString(font, new Vector2(x0, y - 6), label, HorizontalAlignment.Center, len, 11, Muted);
    }

    private void DrawStrip(SectionScene scene, float w, float h, float ph)
    {
        DrawRect(new Rect2(0, ph, w, h - ph), StripBackground);
        var font = ThemeDB.FallbackFont;
        const float left = 16, barW = 220, barH = 7;
        float barY = ph + 12;
        DrawRect(new Rect2(left, barY, barW, barH), Track);
        if (scene.Engaged)
        {
            DrawRect(new Rect2(left, barY, (float)(barW * Math.Clamp(scene.DepthShare, 0, 1)), barH), BarFill);
            DrawString(font, new Vector2(left, barY + 24), string.Format(CultureInfo.InvariantCulture, "Depth {0:0} %", 100 * scene.DepthShare),
                HorizontalAlignment.Left, barW, 12, Muted);
        }
        else
        {
            string gap = string.Format(CultureInfo.InvariantCulture, "Not engaged · {0:0.0} cm to the opening", 100 * scene.GapM);
            DrawString(font, new Vector2(left, barY + 24), gap, HorizontalAlignment.Left, barW + 40, 12, Muted);
        }

        // The stretch: opened / rest half-width, a short bar from green (at rest) to red (the art's full stretch).
        float sx = left + barW + 24, sw = w - sx - 16;
        double stretch = scene.Engaged ? scene.StretchMax : 1.0;
        double share = Math.Clamp((stretch - 1.0) / 1.0, 0, 1);
        DrawRect(new Rect2(sx, barY, sw, barH), Track);
        DrawRect(new Rect2(sx, barY, (float)(sw * share), barH), StretchLow.Lerp(StretchHigh, (float)share));
        string text = string.Format(CultureInfo.InvariantCulture, "Stretch ×{0:0.00}", stretch);
        DrawString(font, new Vector2(sx, barY + 24), text, HorizontalAlignment.Left, sw, 12, scene.Engaged ? Text : Muted);
    }

    private static Vector2[] Closed(Vector2[] pts)
    {
        var res = new Vector2[pts.Length + 1];
        Array.Copy(pts, res, pts.Length);
        res[^1] = pts[0];
        return res;
    }

    private static Color ToColor(SectionColor c) => new((float)c.R, (float)c.G, (float)c.B, (float)c.A);
}
