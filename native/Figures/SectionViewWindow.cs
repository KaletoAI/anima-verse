using System;
using System.Collections.Generic;
using AnimaNative.Hud;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Picture-in-picture window on its own <see cref="CanvasLayer"/> showing a DRAWN, animated lengthwise section through the
/// channel and the part of a running pair interaction (<see cref="FigureManager.SectionViewTarget"/>): a schematic in the
/// channel's own 2D frame, zoomed onto the part and the channel, redrawn every pair frame from the scene's real measures
/// (<see cref="SectionView.Build"/>) with the package's art (<see cref="Art"/>, the neutral tube and capsule without one).
/// It sits in the first screen corner no HUD panel covers (<see cref="Panels"/>, <see cref="SectionViewLayout"/>) until
/// the player drags it by its title bar (<see cref="HandleDragInput"/>); the rest of the window lets the mouse through.
/// </summary>
public sealed partial class SectionViewWindow : CanvasLayer
{
    public const int WindowWidth = 420;
    public const int WindowHeight = 320;
    public const int MarginPx = 16;
    public const int TitleBarHeight = 24;
    public const int ViewportHeight = WindowHeight - TitleBarHeight;
    /// <summary>The strip under the picture with the depth and stretch readouts.</summary>
    public const int StripHeight = 44;
    /// <summary>The picture above the strip.</summary>
    public const int PictureHeight = ViewportHeight - StripHeight;
    /// <summary>Room the framing leaves around the focus area (px).</summary>
    public const int FrameMarginPx = 18;
    public const string TitleText = "Section view";

    public static readonly Color BorderColor = new("d4af62");
    public static readonly Color BackgroundColor = new("15131a");

    private readonly Control _frame;
    private readonly SubViewportContainer _viewportContainer;
    private readonly SubViewport _viewport;
    private readonly SectionCanvas _canvas;
    private readonly StyleBoxFlat _borderStyle;
    private readonly SectionBackdropCapture _backdrop;
    private readonly SectionBackdropCapture _partPicture;

    private FigureManager? _figures;
    private string _ownerName = "";
    private string _receiverName = "";
    private bool _enabled;
    private bool _showing;
    private bool _awaitingCompleted;
    private bool _disposed;
    private double _lastRefreshS = double.NaN;
    private SectionCorner _corner = SectionCorner.BottomRight;
    private readonly List<HudRect> _panelsSeen = new();
    private Vector2 _viewSeen = new(-1, -1);
    private Vector2? _manual;
    private Vector2? _grab;

    /// <summary>Whether the player toggled the section view on for the session (default: off).</summary>
    public bool Enabled => _enabled;

    /// <summary>The <see cref="SubViewport"/> the drawing is rendered into (its texture is the picture under the title bar).</summary>
    public SubViewport Viewport => _viewport;

    /// <summary>The package's drawings (<c>GET /play/section-art</c>); <see cref="SectionArt.Empty"/> draws the neutral fallback.</summary>
    public SectionArt Art { get; set; } = SectionArt.Empty;

    /// <summary>The drawing of the last visible update, or null while hidden.</summary>
    public SectionScene? LastScene { get; private set; }

    /// <summary>The view applied on the last visible update (eased towards <see cref="TargetView"/>), or null while hidden.</summary>
    public SectionViewBox? View { get; private set; }

    /// <summary>The view the last visible update aimed at, before easing; null while hidden.</summary>
    public SectionViewBox? TargetView { get; private set; }

    /// <summary>Whether the last visible update showed an engaged part rather than a relation not yet engaged.</summary>
    public bool ShowsEngaged { get; private set; }

    /// <summary>The part owner and the receiver of the last visible update ("" while hidden).</summary>
    public string OwnerName => _ownerName;
    public string ReceiverName => _receiverName;

    /// <summary>The still picture of the receiving figure behind a drawing whose channel asks for one (§ A1.10 <c>backdrop</c>).</summary>
    public SectionBackdropCapture Backdrop => _backdrop;

    /// <summary>The still picture of the part owner's own mesh a part's outline is measured from when its art asks for it
    /// (§ A1.10 <c>capture</c>); never drawn.</summary>
    public SectionBackdropCapture PartPicture => _partPicture;

    /// <summary>Whether the last update drew the part to its measured outline.</summary>
    public bool ShowsMeasuredPart => LastScene?.Measured == true;

    /// <summary>
    /// How far the part picture's root → tip length, as its camera projects the chain, is from the drawn part's root → tip
    /// on the last update (window px at the applied view's scale), and how far its tip lies off the root's row (the same
    /// unit; a straight chain gives 0). NaN without a part picture.
    /// </summary>
    public double PartLengthErrorPx { get; private set; } = double.NaN;

    /// <summary>How far (metres) the measured mesh reaches past the chain's capsule end (negative: it ends short of it).</summary>
    public double PartMeshBeyondChainM { get; private set; } = double.NaN;
    public double PartBendPx { get; private set; } = double.NaN;

    /// <summary>Whether the picture's last redraw drew a backdrop.</summary>
    public bool ShowsBackdrop => _canvas.Backdrop is not null;

    /// <summary>Filled shapes the last redraw could not triangulate (a degenerate outline is skipped, never drawn wrong).</summary>
    public int SkippedShapes => _canvas.Skipped;

    /// <summary>The clock (seconds) the eased pan and zoom run on (a check sets its own).</summary>
    public Func<double> ClockS { get; set; } = () => Time.GetTicksUsec() / 1e6;

    /// <summary>The HUD's panels in viewport px (null or empty: none); the window keeps clear of them.</summary>
    public Func<IReadOnlyList<HudRect>>? Panels { get; set; }

    /// <summary>The automatic corner the window sits in while it has no <see cref="ManualPosition"/>.</summary>
    public SectionCorner Corner => _corner;

    /// <summary>
    /// Where the player put the window (top-left, viewport px), or null for the automatic corner. A manual position wins
    /// and is only clamped so that the whole window stays on the screen.
    /// </summary>
    public Vector2? ManualPosition
    {
        get => _manual;
        set { _manual = value; UpdatePlacement(force: true); }
    }

    /// <summary>The window's top-left corner in viewport px.</summary>
    public Vector2 WindowPosition => _frame.Position;

    /// <summary>Raised when a title-bar drag ends, with the new top-left position.</summary>
    public event Action<Vector2>? Moved;

    /// <summary>A title-bar drag is running.</summary>
    public bool Dragging => _grab is not null;

    public SectionViewWindow()
    {
        Name = "SectionView";
        Layer = 6;
        Visible = false;

        // Placed by UpdatePlacement; every control ignores the mouse (the title-bar drag is read in HandleDragInput).
        var rootFrame = new Control
        {
            Name = "WindowFrame",
            Size = new Vector2(WindowWidth, WindowHeight),
            CustomMinimumSize = new Vector2(WindowWidth, WindowHeight),
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        _frame = rootFrame;
        AddChild(rootFrame);

        rootFrame.AddChild(new ColorRect
        {
            Name = "Background",
            Size = new Vector2(WindowWidth, WindowHeight),
            Color = BackgroundColor,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        });

        var title = new Label
        {
            Name = "Title",
            Text = TitleText + "  ·  drag to move",
            Position = new Vector2(10f, 0f),
            Size = new Vector2(WindowWidth - 20f, TitleBarHeight),
            VerticalAlignment = VerticalAlignment.Center,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        title.AddThemeColorOverride("font_color", BorderColor);
        title.AddThemeFontSizeOverride("font_size", 12);
        rootFrame.AddChild(title);

        rootFrame.AddChild(new ColorRect
        {
            Name = "TitleDivider",
            Position = new Vector2(0f, TitleBarHeight - 1f),
            Size = new Vector2(WindowWidth, 1f),
            Color = BorderColor,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        });

        _viewportContainer = new SubViewportContainer
        {
            Name = "ViewportContainer",
            Position = new Vector2(0f, TitleBarHeight),
            Size = new Vector2(WindowWidth, ViewportHeight),
            Stretch = false,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        rootFrame.AddChild(_viewportContainer);

        // A 2D-only viewport: the drawing is antialiased by MSAA and can be read back as one picture.
        _viewport = new SubViewport
        {
            Name = "SectionViewport",
            Size = new Vector2I(WindowWidth, ViewportHeight),
            Disable3D = true,
            TransparentBg = false,
            HandleInputLocally = false,
            GuiDisableInput = true,
            Msaa2D = Godot.Viewport.Msaa.Msaa4X,
            RenderTargetUpdateMode = SubViewport.UpdateMode.Disabled,
        };
        _viewportContainer.AddChild(_viewport);

        _canvas = new SectionCanvas
        {
            Name = "SectionCanvas",
            Size = new Vector2(WindowWidth, ViewportHeight),
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        _viewport.AddChild(_canvas);

        _borderStyle = new StyleBoxFlat { BgColor = Colors.Transparent, BorderColor = BorderColor };
        _borderStyle.SetBorderWidthAll(1);
        var border = new Panel
        {
            Name = "Border",
            Size = new Vector2(WindowWidth, WindowHeight),
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        border.AddThemeStyleboxOverride("panel", _borderStyle);
        rootFrame.AddChild(border);

        _backdrop = new SectionBackdropCapture();
        AddChild(_backdrop);
        _partPicture = new SectionBackdropCapture { Name = "SectionPartPicture" };
        AddChild(_partPicture);
    }

    /// <summary>Attach or detach the <see cref="FigureManager"/> this window reads after each pair frame.</summary>
    public void Bind(FigureManager? figures)
    {
        if (ReferenceEquals(_figures, figures))
            return;

        if (_figures is not null && IsInstanceValid(_figures))
        {
            _figures.BeforeTick -= OnBeforeTick;
            _figures.AfterTick -= OnAfterTick;
            _figures.PairChannels.Completed -= OnPairCompleted;
        }

        _figures = figures;
        _awaitingCompleted = false;

        if (_figures is not null && IsInstanceValid(_figures))
        {
            _figures.BeforeTick += OnBeforeTick;
            _figures.AfterTick += OnAfterTick;
            _figures.PairChannels.Completed += OnPairCompleted;
        }

        Refresh();
    }

    /// <summary>Set the session toggle state and immediately show, update or hide.</summary>
    public void SetEnabled(bool enabled)
    {
        _enabled = enabled;
        Refresh();
    }

    /// <summary>Flip the session toggle state.</summary>
    public void Toggle() => SetEnabled(!_enabled);

    private void OnBeforeTick(double _)
    {
        if (_awaitingCompleted)
        {
            _awaitingCompleted = false;
            HideWindow();
        }
    }

    private void OnAfterTick()
    {
        if (_figures is null || !IsInstanceValid(_figures))
        {
            _awaitingCompleted = false;
            HideWindow();
            return;
        }

        if (!_figures.HasLiveOpChainPairEntry())
        {
            _awaitingCompleted = false;
            Refresh();
        }
        else if (!_figures.AnyLiveOpChainManual())
        {
            _awaitingCompleted = true;
        }
    }

    private void OnPairCompleted()
    {
        _awaitingCompleted = false;
        Refresh();
    }

    /// <summary>
    /// Read the current target from <see cref="FigureManager.SectionViewTarget"/>, build this frame's drawing and ease the
    /// view onto it, or hide when disabled or absent.
    /// </summary>
    public void Refresh()
    {
        _awaitingCompleted = false;
        if (_disposed || !_enabled || _figures is null || !IsInstanceValid(_figures))
        {
            HideWindow();
            return;
        }
        if (_figures.SectionViewTarget() is not { } target)
        {
            HideWindow();
            return;
        }
        Show(target.Input, target.Owner.CharacterName, target.Receiver.CharacterName, target.Receiver, target.Owner);
    }

    /// <summary>
    /// Draw <paramref name="input"/>: a new pair (or the first picture) is framed at once, the same pair glides
    /// (<see cref="SectionView.EaseView"/>) so the picture neither jumps nor flickers when the part enters or leaves.
    /// False (and hidden) when the input gives no drawing. A channel whose art asks for the receiver as its backdrop gets
    /// the picture of <paramref name="receiverFigure"/> taken once (<see cref="SectionBackdropCapture"/>) when the drawing
    /// of that channel, receiver and owner starts; it is planned on the framed view of that frame and stays anchored in
    /// the drawing's frame until the window hides or the channel, receiver or owner changes. A part whose art asks for a
    /// capture gets the picture of <paramref name="ownerFigure"/>'s own mesh along its chain the same way
    /// (<see cref="SectionBackdrop.PlanPart"/>); from then on the part is drawn to the outline measured from it.
    /// </summary>
    public bool Show(SectionInput input, string ownerName, string receiverName, Figure? receiverFigure = null, Figure? ownerFigure = null)
    {
        if (_disposed || SectionView.Build(Measured(input), Art) is not { } scene)
        {
            HideWindow();
            return false;
        }
        bool samePair = _showing && View is not null && _ownerName == ownerName && _receiverName == receiverName;
        var aimed = SectionView.Fit(scene.MinX, scene.MinY, scene.MaxX, scene.MaxY, WindowWidth, PictureHeight, FrameMarginPx);
        double now = ClockS();
        var applied = samePair && View is { } last ? SectionView.EaseView(last, aimed, SectionView.EaseShare(now - _lastRefreshS)) : aimed;
        _lastRefreshS = now;
        _ownerName = ownerName;
        _receiverName = receiverName;
        LastScene = scene;
        View = applied;
        TargetView = aimed;
        ShowsEngaged = scene.Engaged;
        _canvas.Set(scene, applied);
        var chArt = Art.ChannelFor(input.ChannelId);
        if (chArt.Backdrop == SectionArt.ReceiverBackdrop && receiverFigure is not null && IsInstanceValid(receiverFigure))
        {
            string key = input.ChannelId + "|" + receiverName + "|" + ownerName;
            if (_backdrop.Key != key && SectionBackdrop.Plan(input, chArt.Up, aimed, WindowWidth, PictureHeight) is { } shot)
                _backdrop.Request(key, receiverFigure, shot);
        }
        else if (_backdrop.Key.Length > 0) _backdrop.Clear();
        var partArt = Art.PartFor(input.PartOp);
        if (partArt.Capture && ownerFigure is not null && IsInstanceValid(ownerFigure) && input.Segments.Count > 0)
        {
            string key = input.PartOp + "|" + ownerName + "|" + receiverName + "|" + input.ChannelId;
            double radius = SectionPart.DrawnRadius(input.Segments);
            if (_partPicture.Key != key && SectionView.UpOf(input, chArt.Up) is { } up
                && SectionBackdrop.PlanPart(input.Segments, up, radius) is { } plan)
            {
                var lastLink = input.Segments[^1];
                var tipEnd = lastLink.B + (lastLink.B - lastLink.A).Normalized() * radius;
                // Only the part's own bones (at the chain's joints, and below them) keep their pose; the rest of the body
                // is collapsed out of the picture.
                var joints = new List<V3>(input.Segments.Count + 1);
                foreach (var sg in input.Segments) joints.Add(sg.A);
                joints.Add(lastLink.B);
                _partPicture.Request(key, ownerFigure, plan.Shot, plan.Cut, new[] { input.Segments[0].A, tipEnd }, joints);
            }
        }
        else if (_partPicture.Key.Length > 0) _partPicture.Clear();
        PartLengthErrorPx = double.NaN;
        PartBendPx = double.NaN;
        if (_partPicture.Shot is { } ps && _partPicture.ProbePx.Count == 2)
        {
            var (rx, ry) = _partPicture.ProbePx[0];
            var (tx, ty) = _partPicture.ProbePx[1];
            double ppm = ps.PxPerM;
            // Measured: the drawn root → tip against the mesh's measured length; else against the chain's capsule end.
            double want = scene.Measured && _partPicture.Profile is { } po ? po.LengthM : (tx - rx) / ppm;
            PartLengthErrorPx = Math.Abs(want - (scene.Tip.X - scene.Root.X)) * applied.Scale;
            PartBendPx = Math.Abs(ty - ry) / ppm * applied.Scale;
            PartMeshBeyondChainM = _partPicture.Profile is { } pm ? pm.LengthM - (tx - rx) / ppm : double.NaN;
        }
        SyncBackdrop();

        if (!_showing)
        {
            _showing = true;
            UpdatePlacement(force: true);
            Visible = true;
        }
        if (_viewport.RenderTargetUpdateMode != SubViewport.UpdateMode.Always)
            _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Always;
        return true;
    }

    /// <summary>
    /// The input this frame is drawn from: <paramref name="input"/>, with the part's outline measured from the part
    /// picture once it is in (§ A1.10 capture) — the part's layers are drawn onto it and the channel opens to it.
    /// </summary>
    private SectionInput Measured(SectionInput input)
    {
        if (_partPicture.Status != SectionBackdropCapture.CaptureState.Ready || _partPicture.Profile is not { } prof
            || !Art.PartFor(input.PartOp).Capture || input.Segments.Count == 0)
            return input;
        return input with { PartOutline = prof };
    }

    private void HideWindow()
    {
        LastScene = null;
        View = null;
        TargetView = null;
        ShowsEngaged = false;
        _ownerName = "";
        _receiverName = "";
        _showing = false;
        if (IsInstanceValid(_backdrop)) _backdrop.Clear();
        if (IsInstanceValid(_partPicture)) _partPicture.Clear();
        PartLengthErrorPx = double.NaN;
        PartBendPx = double.NaN;
        if (IsInstanceValid(_canvas))
        {
            _canvas.SetBackdrop(null, null);
            _canvas.Set(null, default);
        }
        if (IsInstanceValid(_viewport) && _viewport.RenderTargetUpdateMode != SubViewport.UpdateMode.Disabled)
            _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Disabled;
        if (Visible)
            Visible = false;
    }

    public override void _Process(double delta)
    {
        UpdatePlacement();
        if (_showing) SyncBackdrop();
    }

    /// <summary>Hand the canvas the backdrop once it is ready (it arrives a few frames after the request).</summary>
    private void SyncBackdrop()
    {
        if (!IsInstanceValid(_canvas) || !IsInstanceValid(_backdrop)) return;
        bool ready = _backdrop.Status == SectionBackdropCapture.CaptureState.Ready && _backdrop.Texture is not null;
        _canvas.SetBackdrop(ready ? _backdrop.Texture : null, ready ? _backdrop.Shot : null);
    }

    /// <summary>
    /// Put the window where it belongs: the manual position (clamped onto the screen), else the automatic corner — kept
    /// while it stays free of the HUD's panels and re-chosen only when the panels or the view size changed (or
    /// <paramref name="force"/>), so it never hops from frame to frame.
    /// </summary>
    public void UpdatePlacement(bool force = false)
    {
        if (!IsInstanceValid(_frame))
            return;
        Vector2 view = IsInsideTree() ? GetViewport().GetVisibleRect().Size : _viewSeen;
        if (view.X <= 0 || view.Y <= 0)
            return;
        if (_manual is { } manual)
        {
            var (mx, my) = SectionViewLayout.Clamp(manual.X, manual.Y, view.X, view.Y, WindowWidth, WindowHeight);
            _frame.Position = new Vector2((float)mx, (float)my);
            _viewSeen = view;
            return;
        }
        var panels = Panels?.Invoke() ?? Array.Empty<HudRect>();
        bool changed = force || view != _viewSeen || panels.Count != _panelsSeen.Count;
        for (int i = 0; !changed && i < panels.Count; i++)
            changed = panels[i] != _panelsSeen[i];
        if (changed)
        {
            _panelsSeen.Clear();
            _panelsSeen.AddRange(panels);
            _viewSeen = view;
            if (SectionViewLayout.FreeCorner(panels, view.X, view.Y, WindowWidth, WindowHeight, MarginPx, _corner) is { } corner)
                _corner = corner;
        }
        var (x, y) = SectionViewLayout.CornerAt(_corner, view.X, view.Y, WindowWidth, WindowHeight, MarginPx);
        _frame.Position = new Vector2((float)x, (float)y);
    }

    /// <summary>
    /// The title-bar drag, offered every input event before photo mode, the free camera and the HUD's routing take it
    /// (Main's scene-first claim): a left press on the title bar of the showing window starts it, motions move the window
    /// (it stays on the screen), the release ends it and keeps the place (<see cref="Moved"/>). Everything else, and the
    /// rest of the window, is left alone. True when the event was the drag's.
    /// </summary>
    public bool HandleDragInput(InputEvent input)
    {
        switch (input)
        {
            case InputEventMouseButton { ButtonIndex: MouseButton.Left } b when b.Pressed:
            {
                if (_grab is not null) return true;
                if (!Visible || !IsInstanceValid(_frame)) return false;
                var at = _frame.Position;
                if (!SectionViewLayout.OnTitleBar(b.Position.X, b.Position.Y, at.X, at.Y, WindowWidth, TitleBarHeight)) return false;
                _grab = b.Position - at;
                return true;
            }
            case InputEventMouseButton { ButtonIndex: MouseButton.Left }:
            {
                if (_grab is null) return false;
                _grab = null;
                Moved?.Invoke(_frame.Position);
                return true;
            }
            case InputEventMouseButton when _grab is not null:
                return true;
            case InputEventMouseMotion m when _grab is { } grab:
                ManualPosition = m.Position - grab;
                return true;
        }
        return false;
    }

    public override void _ExitTree()
    {
        _disposed = true;
        Bind(null);
        HideWindow();
        _borderStyle.Dispose();
    }
}
