#nullable enable
using System;
using UnityEngine;
using UnityEngine.UI;
using Object = UnityEngine.Object;

namespace Ofsf.ManagedMod;

internal abstract class RelayPanel : IDisposable
{
    protected GameObject? canvas, panel;
    protected Font font = null!;
    private bool ownFont;
    private CanvasScaler scaler = null!;
    private readonly RelayDrag drag = new();
    private string key = "";
    private RelayPoint? saved;
    internal bool Visible => panel != null && panel.activeSelf;
    protected const string Preference = "OFSF.Managed.UI.1.";
    protected static RelayPoint Dock { get; set; } = RelayLayout.Home;
    protected static readonly Color Ink = new(0.09f, 0.16f, 0.23f, 0.97f);
    protected static readonly Color ButtonColor = new(0.15f, 0.28f, 0.37f);
    protected static readonly Color Accent = new(0.46f, 0.94f, 0.83f);

    // Positions are in the scaled canvas, measured from the top right.
    protected static GameObject Box(GameObject parent, string name, int x, int y, int width, int height)
    {
        var box = new GameObject(name);
        var rect = box.AddComponent<RectTransform>();
        rect.SetParent(parent.transform, false);
        rect.anchorMin = rect.anchorMax = rect.pivot = Vector2.one;
        rect.anchoredPosition = new Vector2(x + width, -y);
        rect.sizeDelta = new Vector2(width, height);
        return box;
    }

    protected Text Label(GameObject parent, string value, int x, int y, int w, int h, int size = 16)
    {
        var label = Box(parent, "Label", x, y, w, h).AddComponent<Text>();
        label.font = font;
        label.fontSize = size;
        label.supportRichText = false;
        label.color = Color.white;
        label.raycastTarget = false;
        label.alignment = TextAnchor.MiddleCenter;
        label.text = value;
        return label;
    }

    protected static void Bind(GameObject box, Action click)
    {
        var bg = box.AddComponent<Image>();
        bg.color = ButtonColor;
        var btn = box.AddComponent<Button>();
        btn.targetGraphic = bg;
        btn.onClick.AddListener((UnityEngine.Events.UnityAction)click.Invoke);
    }

    protected Text ButtonLabel(GameObject parent, string title, int x, int y, int w, Action action)
    {
        var box = Box(parent, "Button", x, y, w, 36);
        Bind(box, action);
        return Label(box, title, -w, 0, w, 36);
    }

    protected void CreateCanvas(string name)
    {
        canvas = new GameObject(name);
        Object.DontDestroyOnLoad(canvas);
        var layer = canvas.AddComponent<Canvas>();
        layer.renderMode = RenderMode.ScreenSpaceOverlay;
        layer.sortingOrder = 9998;
        scaler = canvas.AddComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ConstantPixelSize;
        key = Preference + name;
        saved = ReadPosition(key);
        Layout();
        canvas.AddComponent<GraphicRaycaster>();
        try { font = Font.CreateDynamicFontFromOSFont("Microsoft YaHei", 18); ownFont = font != null; }
        catch (Exception) { ownFont = false; }
        if (!ownFont) font = Resources.GetBuiltinResource<Font>("Arial.ttf");
    }

    protected static RelayPoint? ReadPosition(string name)
    {
        try
        {
            if (PlayerPrefs.HasKey(name + ".x") && PlayerPrefs.HasKey(name + ".y"))
                return new(PlayerPrefs.GetFloat(name + ".x"), PlayerPrefs.GetFloat(name + ".y"));
        }
        catch (Exception) { /* Keep the default layout if settings are unavailable. */ }
        return null;
    }

    protected static void StorePosition(string name, RelayPoint position)
    {
        try
        {
            PlayerPrefs.SetFloat(name + ".x", position.X);
            PlayerPrefs.SetFloat(name + ".y", position.Y);
        }
        catch (Exception) { /* The in-memory position remains usable. */ }
    }

    protected RelayLayout Layout()
    {
        var safe = Screen.safeArea;
        var layout = RelayLayout.Fit(Screen.width, Screen.height, safe.x, safe.y, safe.width, safe.height);
        if (scaler.scaleFactor != layout.Scale) scaler.scaleFactor = layout.Scale;
        return layout;
    }

    protected static RelayPoint Mouse(RelayLayout layout)
    {
        var mouse = Input.mousePosition;
        return new(mouse.x / layout.Scale, (Screen.height - mouse.y) / layout.Scale);
    }

    protected static void PlaceRect(RectTransform rect, RelayLayout layout, RelayPoint origin, float width)
    {
        var next = new Vector2(origin.X + width - Screen.width / layout.Scale, -origin.Y);
        if (rect.anchoredPosition != next) rect.anchoredPosition = next;
    }

    // Only the blank strip or the heading can drag. The close button,
    // tabs, inputs and watch timeline always retain their normal clicks.
    protected void LayoutPanel(float gripHeight = 48)
    {
        if (!Visible || Input.GetKeyDown(KeyCode.Escape)) { Hide(); return; }
        var layout = Layout();
        var rect = panel!.GetComponent<RectTransform>();
        var size = rect.sizeDelta;
        var at = layout.At(saved ?? Dock, size.x, size.y);
        if (MsgUI.i.ManagedConsoleVisible || !Application.isFocused) drag.End();
        else
        {
            var mouse = Mouse(layout);
            if (Input.GetMouseButtonDown(0)) drag.Start(mouse, at, size.x - 66, gripHeight);
            if (drag.Pressed)
            {
                var moved = drag.Move(mouse);
                if (drag.Moved)
                {
                    saved = layout.Position(moved, size.x, size.y);
                    at = layout.At(saved.Value, size.x, size.y);
                }
                if (Input.GetMouseButtonUp(0) || !Input.GetMouseButton(0))
                {
                    if (drag.Moved && saved.HasValue) StorePosition(key, saved.Value);
                    drag.End();
                }
            }
        }
        PlaceRect(rect, layout, at, size.x);
    }

    internal void Hide()
    {
        drag.End();
        if (Visible) panel!.SetActive(false);
    }

    public virtual void Dispose()
    {
        if (canvas != null) Object.Destroy(canvas);
        if (ownFont) Object.Destroy(font);
    }
}

