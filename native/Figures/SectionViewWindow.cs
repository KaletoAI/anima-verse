using System;
using System.Collections.Generic;
using AnimaNative.Hud;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Picture-in-picture window on its own <see cref="CanvasLayer"/> showing a live orthographic cross-section through the two
/// figures of a running pair interaction: cut along the channel occupant's axis while the part is engaged, else along the
/// plane through the part's root, its tip and the target opening (<see cref="FigureManager.SectionViewTarget"/>).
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
    public const string TitleText = "Section view";
    /// <summary>Width / height of the section picture (the viewport under the title bar).</summary>
    public const double Aspect = (double)WindowWidth / ViewportHeight;
    public const float NearPlaneM = 0.002f;
    public const float FarPlaneM = 3.0f;

    public static readonly Color BorderColor = new("d4af62");
    public static readonly Color ReceiverColor = new("b9776a");
    public static readonly Color OwnerColor = new("f0d9b8");
    public static readonly Color BackgroundColor = new("14110d");

    private static readonly V3 WorldUp = new(0.0, 1.0, 0.0);

    /// <summary>How far behind the cut plane the shading reaches its darkest tone.</summary>
    public const float ShadeDepthM = 0.22f;

    // Flat and unlit. Behind the cut plane the camera sees the INSIDE of each body (its back faces): those are the
    // cut body and get the full tint, darkening with their distance behind the plane so a hollow reads as one.
    // Outside surfaces (front faces: a limb that lies wholly behind the plane) are held back in a dimmer tone.
    private const string ShaderCode =
        "shader_type spatial; render_mode unshaded, cull_disabled; uniform vec3 tint : source_color; uniform float shade_depth = 0.22; "
        + "void fragment() { float d = clamp(-VERTEX.z / shade_depth, 0.0, 1.0); float k = FRONT_FACING ? 0.42 : mix(1.0, 0.55, d); ALBEDO = tint * k; }";

    private readonly record struct TrackedInstance(
        MeshInstance3D Node,
        Rid Instance,
        Rid MeshRid,
        Rid SkeletonRid,
        Rid ScenarioRid,
        bool IsOwner);

    private readonly Control _frame;
    private readonly SubViewportContainer _viewportContainer;
    private readonly SubViewport _viewport;
    private readonly Camera3D _camera;
    private readonly Godot.Environment _environment;
    private readonly Shader _shader;
    private readonly ShaderMaterial _ownerMaterial;
    private readonly ShaderMaterial _receiverMaterial;
    private readonly StyleBoxFlat _borderStyle;

    private readonly List<TrackedInstance> _instances = new();
    private readonly List<(MeshInstance3D Node, bool IsOwner)> _meshScratch = new();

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

    /// <summary>The isolated <see cref="SubViewport"/> rendering the cut bodies.</summary>
    public SubViewport Viewport => _viewport;

    /// <summary>The orthographic <see cref="Camera3D"/> placed on the cut plane.</summary>
    public Camera3D Camera => _camera;

    /// <summary>Number of live <see cref="RenderingServer"/> mesh instances in the section viewport's scenario.</summary>
    public int InstanceCount => _instances.Count;

    /// <summary>The frame applied on the last visible update (eased towards <see cref="TargetFrame"/>), or <c>null</c> while hidden.</summary>
    public SectionFrame? LastFrame { get; private set; }

    /// <summary>The frame the last visible update aimed at, before easing; <c>null</c> while hidden.</summary>
    public SectionFrame? TargetFrame { get; private set; }

    /// <summary>Whether the last visible update showed an engaged part (an occupant) rather than a relation not yet engaged.</summary>
    public bool ShowsEngaged { get; private set; }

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

        _shader = new Shader { Code = ShaderCode };
        _ownerMaterial = new ShaderMaterial { Shader = _shader };
        _ownerMaterial.SetShaderParameter("tint", OwnerColor);
        _receiverMaterial = new ShaderMaterial { Shader = _shader };
        _receiverMaterial.SetShaderParameter("tint", ReceiverColor);

        _environment = new Godot.Environment
        {
            BackgroundMode = Godot.Environment.BGMode.Color,
            BackgroundColor = BackgroundColor,
            AmbientLightSource = Godot.Environment.AmbientSource.Disabled,
            ReflectedLightSource = Godot.Environment.ReflectionSource.Disabled,
            TonemapMode = Godot.Environment.ToneMapper.Linear,
        };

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

        var background = new ColorRect
        {
            Name = "Background",
            Position = Vector2.Zero,
            Size = new Vector2(WindowWidth, WindowHeight),
            Color = BackgroundColor,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        rootFrame.AddChild(background);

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

        var divider = new ColorRect
        {
            Name = "TitleDivider",
            Position = new Vector2(0f, TitleBarHeight - 1f),
            Size = new Vector2(WindowWidth, 1f),
            Color = BorderColor,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        rootFrame.AddChild(divider);

        _viewportContainer = new SubViewportContainer
        {
            Name = "ViewportContainer",
            Position = new Vector2(0f, TitleBarHeight),
            Size = new Vector2(WindowWidth, ViewportHeight),
            Stretch = false,
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        rootFrame.AddChild(_viewportContainer);

        _viewport = new SubViewport
        {
            Name = "SectionViewport",
            OwnWorld3D = true,
            Size = new Vector2I(WindowWidth, ViewportHeight),
            TransparentBg = false,
            HandleInputLocally = false,
            GuiDisableInput = true,
            Msaa3D = Godot.Viewport.Msaa.Msaa4X,
            RenderTargetUpdateMode = SubViewport.UpdateMode.Disabled,
        };
        _viewportContainer.AddChild(_viewport);

        _camera = new Camera3D
        {
            Name = "SectionCamera",
            Projection = Camera3D.ProjectionType.Orthogonal,
            KeepAspect = Camera3D.KeepAspectEnum.Height,
            Size = (float)(2.0 * SectionView.DefaultHalfHeightM),
            Near = NearPlaneM,
            Far = FarPlaneM,
            Current = true,
            Environment = _environment,
        };
        _viewport.AddChild(_camera);

        _borderStyle = new StyleBoxFlat
        {
            BgColor = Colors.Transparent,
            BorderColor = BorderColor,
        };
        _borderStyle.SetBorderWidthAll(1);

        var border = new Panel
        {
            Name = "Border",
            Position = Vector2.Zero,
            Size = new Vector2(WindowWidth, WindowHeight),
            MouseFilter = Control.MouseFilterEnum.Ignore,
        };
        border.AddThemeStyleboxOverride("panel", _borderStyle);
        rootFrame.AddChild(border);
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

    /// <summary>Set the session toggle state and immediately show, update or hide and free instances.</summary>
    public void SetEnabled(bool enabled)
    {
        _enabled = enabled;
        Refresh();
    }

    /// <summary>Flip the session toggle state.</summary>
    public void Toggle() => SetEnabled(!_enabled);

    /// <summary>Count the visible <see cref="MeshInstance3D"/> nodes under a rigged figure's body.</summary>
    public static int CountVisibleMeshes(Figure figure)
    {
        var list = new List<(MeshInstance3D Node, bool IsOwner)>();
        CollectVisibleFigureMeshes(figure, isOwner: false, list);
        return list.Count;
    }

    private void OnBeforeTick(double _)
    {
        if (_awaitingCompleted)
        {
            _awaitingCompleted = false;
            HideAndFree();
        }
    }

    private void OnAfterTick()
    {
        if (_figures is null || !IsInstanceValid(_figures))
        {
            _awaitingCompleted = false;
            HideAndFree();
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
    /// Read the current occupant from <see cref="FigureManager.SectionViewTarget"/>, place the camera on the cut plane
    /// and sync the <see cref="RenderingServer"/> instances, or hide and free them when disabled or absent.
    /// </summary>
    public void Refresh()
    {
        _awaitingCompleted = false;
        if (_disposed || !_enabled || _figures is null || !IsInstanceValid(_figures))
        {
            HideAndFree();
            return;
        }

        if (_figures.SectionViewTarget() is not { } target)
        {
            HideAndFree();
            return;
        }

        var owner = target.Owner;
        var receiver = target.Receiver;
        Vector3 right = receiver.IsInsideTree() ? receiver.GlobalTransform.Basis.X : receiver.Transform.Basis.X;
        var fallbackSide = new V3(right.X, right.Y, right.Z);
        SectionFrame? aimed = target.Engaged
            ? SectionView.Frame(target.SegmentsWorld, WorldUp, fallbackSide)
            : SectionView.RelationFrame(target.Root, target.Tip, target.Opening, WorldUp, fallbackSide, Aspect);
        if (aimed is not { } frame)
        {
            HideAndFree();
            return;
        }

        World3D? world3d = _viewport.FindWorld3D() ?? _viewport.World3D;
        if (world3d is null || !world3d.Scenario.IsValid)
        {
            HideAndFree();
            return;
        }

        _meshScratch.Clear();
        CollectVisibleFigureMeshes(owner, isOwner: true, _meshScratch);
        CollectVisibleFigureMeshes(receiver, isOwner: false, _meshScratch);
        if (_meshScratch.Count == 0)
        {
            HideAndFree();
            return;
        }

        // A new pair (or the first picture) is framed at once; the same pair glides between its frames (engaged or not)
        // so the picture neither jumps nor flickers when the part enters or leaves the channel.
        bool samePair = _showing && LastFrame is not null
                        && _ownerName == owner.CharacterName && _receiverName == receiver.CharacterName;
        EnsureInstances(owner.CharacterName, receiver.CharacterName, world3d.Scenario, _meshScratch);
        if (_instances.Count == 0)
        {
            HideAndFree();
            return;
        }

        double now = ClockS();
        var applied = samePair && LastFrame is { } last
            ? SectionView.Ease(last, frame, SectionView.EaseShare(now - _lastRefreshS))
            : frame;
        _lastRefreshS = now;
        UpdateInstancesAndCamera(applied);
        LastFrame = applied;
        TargetFrame = frame;
        ShowsEngaged = target.Engaged;

        if (!_showing)
        {
            _showing = true;
            _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Always;
            UpdatePlacement(force: true);
            Visible = true;
        }
        else if (_viewport.RenderTargetUpdateMode != SubViewport.UpdateMode.Always)
        {
            _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Always;
        }
    }

    private void EnsureInstances(
        string ownerName,
        string receiverName,
        Rid scenario,
        List<(MeshInstance3D Node, bool IsOwner)> wanted)
    {
        bool rebuild = _ownerName != ownerName
            || _receiverName != receiverName
            || _instances.Count != wanted.Count;

        if (!rebuild)
        {
            for (int i = 0; i < wanted.Count; i++)
            {
                var cur = _instances[i];
                var (mi, isOwner) = wanted[i];
                if (!IsInstanceValid(mi) || !ReferenceEquals(cur.Node, mi) || cur.IsOwner != isOwner || mi.Mesh is not { } mesh)
                {
                    rebuild = true;
                    break;
                }
                Rid meshRid = mesh.GetRid();
                Rid skelRid = mi.GetSkinReference() is { } sr ? sr.GetSkeleton() : default;
                if (cur.MeshRid != meshRid || cur.SkeletonRid != skelRid || cur.ScenarioRid != scenario)
                {
                    rebuild = true;
                    break;
                }
            }
        }

        if (!rebuild)
            return;

        FreeInstances();
        _ownerName = ownerName;
        _receiverName = receiverName;

        Rid ownerMatRid = _ownerMaterial.GetRid();
        Rid receiverMatRid = _receiverMaterial.GetRid();

        for (int i = 0; i < wanted.Count; i++)
        {
            var (mi, isOwner) = wanted[i];
            if (!IsInstanceValid(mi) || mi.Mesh is not { } mesh)
                continue;
            Rid meshRid = mesh.GetRid();
            if (!meshRid.IsValid)
                continue;

            Rid inst = RenderingServer.InstanceCreate2(meshRid, scenario);
            if (!inst.IsValid)
                continue;

            Rid skelRid = default;
            if (mi.GetSkinReference() is { } skinRef)
            {
                skelRid = skinRef.GetSkeleton();
                if (skelRid.IsValid)
                    RenderingServer.InstanceAttachSkeleton(inst, skelRid);
            }

            RenderingServer.InstanceGeometrySetMaterialOverride(inst, isOwner ? ownerMatRid : receiverMatRid);
            RenderingServer.InstanceGeometrySetCastShadowsSetting(inst, RenderingServer.ShadowCastingSetting.Off);
            _instances.Add(new TrackedInstance(mi, inst, meshRid, skelRid, scenario, isOwner));
        }
    }

    private void UpdateInstancesAndCamera(SectionFrame frame)
    {
        for (int i = 0; i < _instances.Count; i++)
        {
            var entry = _instances[i];
            var mi = entry.Node;
            if (!IsInstanceValid(mi) || mi.Mesh is not { } mesh)
                continue;

            Transform3D xf = mi.IsInsideTree() ? mi.GlobalTransform : DetachedGlobalTransform(mi);
            RenderingServer.InstanceSetTransform(entry.Instance, xf);

            int shapes = mi.GetBlendShapeCount();
            for (int b = 0; b < shapes; b++)
                RenderingServer.InstanceSetBlendShapeWeight(entry.Instance, b, mi.GetBlendShapeValue(b));
        }

        var basis = new Basis(ToVector3(frame.Right), ToVector3(frame.Up), ToVector3(frame.Back));
        _camera.Transform = new Transform3D(basis, ToVector3(frame.Centre));
        _camera.Size = (float)(2.0 * frame.HalfHeightM);
    }

    private void HideAndFree()
    {
        LastFrame = null;
        TargetFrame = null;
        ShowsEngaged = false;
        FreeInstances();
        _ownerName = "";
        _receiverName = "";
        _showing = false;
        if (IsInstanceValid(_viewport) && _viewport.RenderTargetUpdateMode != SubViewport.UpdateMode.Disabled)
            _viewport.RenderTargetUpdateMode = SubViewport.UpdateMode.Disabled;
        if (Visible)
            Visible = false;
    }

    private void FreeInstances()
    {
        for (int i = 0; i < _instances.Count; i++)
        {
            Rid rid = _instances[i].Instance;
            if (rid.IsValid)
                RenderingServer.FreeRid(rid);
        }
        _instances.Clear();
    }

    public override void _Process(double delta) => UpdatePlacement();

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

    private static void CollectVisibleFigureMeshes(
        Figure figure,
        bool isOwner,
        List<(MeshInstance3D Node, bool IsOwner)> into)
    {
        if (!IsInstanceValid(figure)
            || figure.Skeleton is not { } skel || !IsInstanceValid(skel)
            || figure.Body is not { } body || !IsInstanceValid(body))
        {
            return;
        }

        if (body.IsInsideTree())
        {
            if (!body.IsVisibleInTree())
                return;
        }
        else
        {
            for (Node? n = body; n is Node3D n3; n = n.GetParent())
            {
                if (!n3.Visible)
                    return;
            }
        }

        CollectFromNode(body, isOwner, into);
    }

    private static void CollectFromNode(
        Node node,
        bool isOwner,
        List<(MeshInstance3D Node, bool IsOwner)> into)
    {
        if (!IsInstanceValid(node))
            return;
        if (node is Node3D n3 && !n3.Visible)
            return;

        if (node is MeshInstance3D mi && mi.Mesh is not null && !mi.HasMeta(World.SubmergedGhost.Meta))
        {
            if (!mi.IsInsideTree() || mi.IsVisibleInTree())
                into.Add((mi, isOwner));
        }

        foreach (Node child in node.GetChildren())
            CollectFromNode(child, isOwner, into);
    }

    private static Transform3D DetachedGlobalTransform(Node3D node)
    {
        Transform3D xf = Transform3D.Identity;
        for (Node? cur = node; cur is Node3D n3; cur = cur.GetParent())
            xf = n3.Transform * xf;
        return xf;
    }

    private static Vector3 ToVector3(V3 v) => new((float)v.X, (float)v.Y, (float)v.Z);

    public override void _ExitTree()
    {
        _disposed = true;
        Bind(null);
        HideAndFree();
        if (IsInstanceValid(_camera))
            _camera.Environment = null;
        _borderStyle.Dispose();
        _ownerMaterial.Dispose();
        _receiverMaterial.Dispose();
        _shader.Dispose();
        _environment.Dispose();
    }
}
