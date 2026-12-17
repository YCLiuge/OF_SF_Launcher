#nullable enable
using UnityEngine;
using UnityEngine.Video;
using Object = UnityEngine.Object;

namespace BilibiliScreenModule;

// Keep the decoder's render target separate from the texture shown on the
// world quad. An uninitialised ARGB render target can be fully transparent.
internal sealed partial class WorldScreen
{
    private Texture2D? poster;
    private bool standby, errorCard;
    internal bool Completed => Ended;
    internal void SetVisible(bool visible)
    {
        if (_root != null) _root.GetComponent<MeshRenderer>().enabled = visible;
    }

    internal void OpenMedia(string uri, bool live = false)
    {
        Open(uri, live);
    }

    internal void ResumeAfterEnd()
    {
        Ended = false;
        _playingRequested = null;
        _sync.Reset(Time.unscaledTime);
    }


    internal void ShowPoster(bool visible, bool failed = false)
    {
        if (_material == null || standby == visible && (!visible || errorCard == failed)) return;
        if (visible)
        {
            if (poster == null || errorCard != failed)
            {
                const int width = 128, height = 72;
                var pixels = new Color32[width * height];
                var accent = failed ? new Color32(255, 155, 67, 255) : new Color32(77, 232, 209, 255);
                var ink = new Color32(15, 32, 50, 255);
                for (int y = 0; y < height; y++)
                for (int x = 0; x < width; x++)
                {
                    bool border = x < 2 || y < 2 || x >= width - 2 || y >= height - 2;
                    bool mark = failed
                        ? x is >= 62 and <= 65 && (y is >= 31 and <= 45 or >= 25 and <= 28)
                        : x is >= 58 and <= 73 && System.Math.Abs(y - 36) * 2 <= 74 - x;
                    pixels[y * width + x] = border || mark ? accent : ink;
                }
                poster ??= new Texture2D(width, height, TextureFormat.RGBA32, false)
                {
                    name = "OFSF.WatchStandby", wrapMode = TextureWrapMode.Clamp,
                    filterMode = FilterMode.Bilinear
                };
                poster.SetPixels32(pixels);
                poster.Apply(false, false);
                errorCard = failed;
            }
            _material.mainTexture = poster;
        }
        else _material.mainTexture = _texture;
        standby = visible;
        ApplyDisplaySize();
    }

    // One native decoder can disappear during a scene change. Still detach its
    // target, release the other slot and deactivate the whole hierarchy.
    private static void ReleaseDecoder(VideoPlayer player, AudioSource? audio)
    {
        try { if (audio != null) audio.mute = true; }
        catch (System.Exception) { }
        try { player.Stop(); }
        catch (System.Exception) { }
        try { player.targetTexture = null; }
        catch (System.Exception) { }
    }

    private void ReleasePoster()
    {
        if (poster != null) Object.Destroy(poster);
        poster = null;
        standby = false;
    }
}
