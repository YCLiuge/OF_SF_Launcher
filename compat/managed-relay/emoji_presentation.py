"""Shared build-time presentation edits for the author's 60484ca emoji module.

Both hosts retain their transport and resolve the sender before passing a
target to the native bubble. Never edit the author's original source in place.
"""
import argparse
from pathlib import Path


def _once(text, old, new=""):
    if text.count(old) != 1:
        raise ValueError("Unexpected author emoji source: " + old)
    return text.replace(old, new)


def _omit(text, start, end):
    first = text.index(start)
    return text[:first] + text[text.index(end, first + len(start)):]


def chat(text):
    """Keep the native pooled square, hit target and Expression row, with no caption."""
    text = text.replace("\r\n", "\n")
    text = _once(text, '    private const string LabelName = "EmojiModuleLabel";\n')
    text = _once(text, "        public Text Label = null!;\n")
    text = _once(text, "iconRect.offsetMin = new Vector2(6, 26); iconRect.offsetMax = new Vector2(-6, -6);",
                 "iconRect.offsetMin = Vector2.zero; iconRect.offsetMax = Vector2.zero;")
    text = _omit(text, "        var labelGo = new GameObject(LabelName);", "        state.Overlay = go;")
    text = _omit(text, "        state.Label.text =", "        state.Click =")
    text = _omit(text, "            foreach (var text in ctrl!.GetComponentsInChildren<Text>(true))",
                 "        });\n        _choices.Clear();")
    return text


def bubble(text):
    """Retain the game's title bubble pool, attachment, timing and sprite restoration."""
    text = text.replace("\r\n", "\n").replace("NativeEmojiBubble", "NativeStickerBubble")
    text = _once(text, "using mod.st;\n")
    text = _once(text, "using Chat.Client;\n")
    text = _omit(text, "    private static Unit? ResolveUnit(", "    private static void Prepare(")
    text = _omit(text, "            var unit = ResolveUnit(", "            // Use a real existing config")
    text = _once(text, "Show(EmojiEnvelope message, Sprite sprite)", "Show(Transform target, Sprite sprite)")
    text = _once(text, "_disposed || message == null", "_disposed || target == null")
    text = _once(text, "Sprite Sprite, string Hash);", "Sprite Sprite);")
    text = _once(text, "Sprite Custom, string Hash);", "Sprite Custom);")
    text = _once(text, "new Request(target, sprite, message.Hash)", "new Request(target, sprite)")
    text = _once(text, "request.Sprite, request.Hash);", "request.Sprite);")
    return text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("chat", "bubble"))
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.target.resolve():
        parser.error("Use a separate build output file.")
    result = {"chat": chat, "bubble": bubble}[args.part](args.source.read_text(encoding="utf-8-sig"))
    args.target.parent.mkdir(parents=True, exist_ok=True)
    if not args.target.exists() or args.target.read_text(encoding="utf-8-sig") != result:
        args.target.write_text(result, encoding="utf-8", newline="\n")
