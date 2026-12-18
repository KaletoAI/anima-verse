using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text.Json.Nodes;
using AnimaNative.Hud;
using Godot;

namespace AnimaNative.Check;

/// <summary>Drive HudOverlay._Input against the gdCEF method boundary without starting Chromium.</summary>
public partial class HudInputProbe : HudOverlay
{
    public override void _Ready() { SetProcess(false); SetProcessInput(false); }

    public partial class Browser : Node
    {
        public readonly List<string> Messages = new();
        public readonly List<(int Code, bool Pressed)> Keys = new();
        /// <summary>The pointer buttons and wheel notches the page received, in order (`left_down`, `left_up`, `wheel`, …).</summary>
        public readonly List<string> Mouse = new();
        public void set_mouse_moved(int x, int y) { }
        public void set_mouse_left_down() => Mouse.Add("left_down");
        public void set_mouse_left_up() => Mouse.Add("left_up");
        public void set_mouse_right_down() => Mouse.Add("right_down");
        public void set_mouse_right_up() => Mouse.Add("right_up");
        public void set_mouse_middle_down() => Mouse.Add("middle_down");
        public void set_mouse_middle_up() => Mouse.Add("middle_up");
        public void set_mouse_wheel_vertical(int notches, bool shift, bool ctrl, bool alt) => Mouse.Add("wheel");
        public void set_mouse_wheel_horizontal(int notches, bool shift, bool ctrl, bool alt) => Mouse.Add("wheel");
        /// <summary>No painted page: the overlay assumes one CSS px per window px.</summary>
        public Variant get_texture() => default;
        public bool js_emit(string channel, string data)
        {
            if (channel != Channel) throw new InvalidOperationException("wrong HUD channel");
            Messages.Add(data); return true;
        }
        public void set_key_pressed(int code, bool pressed, bool shift, bool alt, bool ctrl)
            => Keys.Add((code, pressed));
    }

    /// <summary>Make <paramref name="hud"/> a loaded overlay whose browser is <paramref name="browser"/> (no Chromium).</summary>
    private static void Fake(HudInputProbe hud, Browser browser, TextureRect rect)
    {
        const BindingFlags flags = BindingFlags.Instance | BindingFlags.NonPublic;
        var cef = (GdCef)Activator.CreateInstance(typeof(GdCef), flags, null, new object[] { browser }, null)!;
        typeof(GdCef).GetField("_browser", flags)!.SetValue(cef, browser);
        void Set(string name, object value) => typeof(HudOverlay).GetField(name, flags)!.SetValue(hud, value);
        Set("_cef", cef); Set("_rect", rect); Set("_loaded", true);
        var phase = typeof(HudOverlay).GetField("_phase", flags)!;
        phase.SetValue(hud, Enum.Parse(phase.FieldType, "Hud"));
    }

    /// <summary>
    /// A loaded overlay with a fake browser in its OWN viewport under <paramref name="host"/>, so a check can read whether
    /// <see cref="HudOverlay._Input"/> handled an event (<see cref="Viewport.IsInputHandled"/>, after
    /// <see cref="ResetHandled"/>) and pass an unhandled one on, the way the engine does. The overlay's rect sits at the
    /// viewport origin; one CSS px is one window px.
    /// </summary>
    internal static (HudInputProbe Hud, Browser Browser, SubViewport Viewport) Attached(Node host)
    {
        var viewport = new SubViewport { Name = "HudProbeViewport", Size = new Vector2I(1600, 900), HandleInputLocally = true };
        host.AddChild(viewport);
        var hud = new HudInputProbe();
        viewport.AddChild(hud);
        var browser = new Browser();
        hud.AddChild(browser);
        var rect = new TextureRect { MouseFilter = Control.MouseFilterEnum.Ignore };
        hud.AddChild(rect);
        Fake(hud, browser, rect);
        return (hud, browser, viewport);
    }

    /// <summary>Clear the viewport's handled flag the way the engine does at the start of every pushed event.</summary>
    internal static void ResetHandled(SubViewport viewport) => viewport.PushInput(new InputEventAction());

    public static int Run()
    {
        var hud = new HudInputProbe();
        var browser = new Browser();
        var rect = new TextureRect();
        var tree = (SceneTree)Engine.GetMainLoop();
        tree.Root.AddChild(hud);
        Fake(hud, browser, rect);
        int n = 0;
        void Is(string label, bool ok) { n++; if (!ok) throw new InvalidOperationException("hud text: " + label); }
        void KeyEvent(Key key, uint unicode, bool pressed, bool ctrl = false, bool alt = false, bool meta = false, bool echo = false)
        {
            using var e = new InputEventKey { Keycode = key, PhysicalKeycode = key, Unicode = unicode,
                Pressed = pressed, CtrlPressed = ctrl, AltPressed = alt, MetaPressed = meta, Echo = echo };
            hud._Input(e);
        }
        try
        {
            hud.Ui.Apply(new JsonObject { ["typing"] = true });
            KeyEvent(Key.Period, '.', true); KeyEvent(Key.Period, 0, false);
            Is("older v4 page keeps CEF keys without text capability", browser.Keys.Count == 2 && browser.Messages.Count == 0);
            browser.Keys.Clear();
            hud.Ui.Apply(new JsonObject { ["textInput"] = true });
            KeyEvent(Key.Period, '.', true);
            Is("typing period emits text", browser.Messages.Count == 1
                && JsonNode.Parse(browser.Messages[0])!["value"]!.GetValue<string>() == "."
                && JsonNode.Parse(browser.Messages[0])!["kind"]!.GetValue<string>() == "text");
            Is("typing period bypasses set_key_pressed", browser.Keys.Count == 0);
            KeyEvent(Key.Period, '.', true, echo: true);
            Is("key repeat inserts again", browser.Messages.Count == 2);
            hud.Ui.Apply(new JsonObject { ["typing"] = false, ["overlayOpen"] = true });
            KeyEvent(Key.Period, 0, false);
            Is("release stays suppressed after typing ends and loses Unicode", browser.Keys.Count == 0);
            KeyEvent(Key.Period, '.', true); KeyEvent(Key.Period, 0, false);
            Is("not typing keeps old CEF path", browser.Keys.Count == 2 && browser.Messages.Count == 2
                && browser.Keys[0] == (46, true));
            hud.Ui.Apply(new JsonObject { ["typing"] = true });
            browser.Keys.Clear();
            foreach (var key in new[] { Key.Enter, Key.Backspace, Key.Delete, Key.Tab, Key.Left, Key.Home, Key.End, Key.Escape })
            { KeyEvent(key, 0, true); KeyEvent(key, 0, false); }
            Is("editing and navigation remain on CEF", browser.Keys.Count == 16);
            KeyEvent(Key.F2, 0, true); KeyEvent(Key.F2, 0, false);
            KeyEvent(Key.F3, 0, true); KeyEvent(Key.F3, 0, false);
            Is("F2/F3 stay with scene even while typing; Main owns their typing gate",browser.Keys.Count==16);
            foreach (var key in new[] { Key.A, Key.C, Key.V, Key.X, Key.Z })
            { KeyEvent(key, (uint)key, true, ctrl: true); KeyEvent(key, 0, false, ctrl: true); }
            Is("Ctrl shortcuts remain on CEF", browser.Keys.Count == 26);
            KeyEvent(Key.Q, '@', true, ctrl: true, alt: true);
            KeyEvent(Key.Q, 0, false);
            Is("AltGr text and release bypass CEF", browser.Keys.Count == 26 && browser.Messages.Count == 3);
            KeyEvent(Key.F11, 0, true);
            Is("F11 stays with window", browser.Keys.Count == 26);
            KeyEvent(Key.F9, 0, true); KeyEvent(Key.F9, 0, false);
            Is("F9 stays with the scene (nav overlay) even while typing", browser.Keys.Count == 26);
            hud.Ui.Apply(new JsonObject { ["textInput"] = false });
            KeyEvent(Key.Space, ' ', true); KeyEvent(Key.Space, 0, false);
            Is("typing in a checkbox or select keeps CEF keys", browser.Keys.Count == 28 && browser.Messages.Count == 3);
            hud.Ui.Apply(new JsonObject { ["typing"] = false, ["overlayOpen"] = false });
            KeyEvent(Key.Period, '.', true);
            Is("scene retains keys without HUD ownership", browser.Keys.Count == 28 && browser.Messages.Count == 3);
            return n;
        }
        finally { hud.Free(); browser.Free(); rect.Free(); }
    }
}
