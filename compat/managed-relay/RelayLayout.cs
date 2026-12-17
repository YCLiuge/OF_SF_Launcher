#nullable enable
using System;

namespace Ofsf.ManagedMod;

// Values are in scaled canvas units, with (0,0) at the top left. Only the
// fractions are saved, so changing monitor, aspect or DPI never loses a panel.
internal readonly record struct RelayPoint(float X, float Y);
internal readonly record struct RelayLayout(float Scale, float Left, float Top, float Width, float Height)
{
    internal const float GripWidth = 48, GripHeight = 32, Margin = 8;
    internal static readonly RelayPoint Home = new(0, .48f);

    internal static RelayLayout Fit(int width, int height, float x, float y, float w, float h)
    {
        width = Math.Max(1, width);
        height = Math.Max(1, height);
        if (!(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= width && y + h <= height))
        {
            x = y = 0;
            w = width;
            h = height;
        }
        float scale = Math.Min(Math.Max(1, height / 900f), Math.Min(w / 480, h / 560));
        return new(scale, x / scale + Margin, (height - y - h) / scale + Margin,
            w / scale - 2 * Margin, h / scale - 2 * Margin);
    }

    private static float Fraction(float value, float fallback) =>
        float.IsFinite(value) ? Math.Clamp(value, 0, 1) : fallback;

    internal RelayPoint At(RelayPoint fraction, float w, float h) =>
        new(Left + Fraction(fraction.X, Home.X) * Math.Max(0, Width - w),
            Top + Fraction(fraction.Y, Home.Y) * Math.Max(0, Height - h));

    internal RelayPoint Position(RelayPoint topLeft, float w, float h) =>
        new(Fraction((topLeft.X - Left) / Math.Max(1, Width - w), Home.X),
            Fraction((topLeft.Y - Top) / Math.Max(1, Height - h), Home.Y));
}

internal sealed class RelayDrag
{
    private RelayPoint start, origin;
    internal bool Pressed { get; private set; }
    internal bool Moved { get; private set; }

    internal bool Start(RelayPoint mouse, RelayPoint box, float w, float h)
    {
        if (mouse.X < box.X || mouse.X >= box.X + w || mouse.Y < box.Y || mouse.Y >= box.Y + h) return false;
        start = mouse;
        origin = box;
        Pressed = true;
        Moved = false;
        return true;
    }

    internal RelayPoint Move(RelayPoint mouse)
    {
        if (!Pressed) return origin;
        float dx = mouse.X - start.X, dy = mouse.Y - start.Y;
        Moved |= dx * dx + dy * dy >= 25;
        return Moved ? new(origin.X + dx, origin.Y + dy) : origin;
    }

    internal bool End()
    {
        bool clicked = Pressed && !Moved;
        Pressed = Moved = false;
        return clicked;
    }
}
