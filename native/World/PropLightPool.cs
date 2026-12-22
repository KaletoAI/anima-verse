using System;
using System.Collections.Generic;
using AnimaNative.Scene;
using Godot;
using CoreVec3 = AnimaNative.Overview.Vec3;

namespace AnimaNative.World;

/// <summary>
/// The prop light pool of the 3D client (the browser scene's lightPool.ts <c>LightPool</c>): SIX permanent OmniLight3D
/// slots (no shadows), re-assigned by <see cref="PropLights.PickLights"/> at 5 Hz from every registered source, faded
/// over 0.4 s and flickered per frame, with a night gate; plus one additive halo per source that has a <c>glow_m</c>
/// (not limited by the pool: a distant lamp still glows). The state is <see cref="LightPoolState"/> (Godot-free,
/// vector-checked arithmetic); this node only copies its outputs onto the lights and halos.
///
/// Units: a three PointLight intensity I (decay 2, distance <c>range_m</c>) becomes an OmniLight3D energy I/π
/// (<see cref="Sky.StageLight.Energy"/>, the stage's mapping). three lights a Lambert surface with
/// <c>albedo/π · I · colour · N·L · (1 − (d/R)⁴)₊² / max(d², 0.01)</c> (lights_pars_begin <c>getDistanceAttenuation</c>);
/// Godot 4.7.2 with <c>(albedo/π) · (E·π) · colour · N·L · (1 − (d/R)⁴)₊² · max(d, 1e-4)^−attenuation</c>
/// (light_storage.cpp ×π, scene_forward_lights_inc.glsl <c>get_omni_attenuation</c>). With attenuation 2 and range R =
/// <c>range_m</c> both agree for d ≥ 0.1 m; right at an omni lamp a negative twin takes light back
/// with a glow_m (<see cref="PropLights.NearRangeM"/>). The omni specular amount is <c>light_specular · 2</c> = 1 at Godot's default
/// 0.5, three's unscaled GGX.
/// </summary>
public sealed partial class PropLightPool : Node3D
{
    /// <summary>three's PointLight with distance 0 has no cutoff; an OmniLight3D needs a range.</summary>
    public const float UnboundedRangeM = 4096f;

    private readonly OmniLight3D[] _lamps = new OmniLight3D[PropLights.MaxSlots];
    /// <summary>Paket 3: each slot's spot twin — a slot shows the omni or the spot, whichever its source is.</summary>
    private readonly SpotLight3D[] _spots = new SpotLight3D[PropLights.MaxSlots];
    /// <summary>Each omni slot's near-field twin (<see cref="PropLights.NearRangeM"/>): negative, so it takes light back.</summary>
    private readonly OmniLight3D[] _near = new OmniLight3D[PropLights.MaxSlots];
    private readonly Dictionary<string, MeshInstance3D[]> _halos = new();
    /// <summary>Paket 3 D3: a registration handle → its lamps (state ids) and each lamp's offset from the handle position.</summary>
    private readonly Dictionary<string, (string Id, Vector3 Delta)[]> _handles = new();
    /// <summary>Paket 3 D7: the light pool decal of a state source, made on its first use.</summary>
    private readonly Dictionary<string, Decal> _pools = new();
    private static GradientTexture2D? _poolTexture;
    private static GradientTexture2D? _haloTexture;
    private Random _rng = new();

    public LightPoolState State { get; } = new();

    /// <summary>The last frame's slot outputs (for the check and the perf readout).</summary>
    public LightSlotOutput[] LastSlots { get; private set; } = Array.Empty<LightSlotOutput>();

    public PropLightPool()
    {
        Name = "PropLights";
        for (int i = 0; i < _lamps.Length; i++)
        {
            _lamps[i] = new OmniLight3D
            {
                Name = $"Lamp{i}",
                ShadowEnabled = false,
                OmniAttenuation = 2f,
                OmniRange = 1f,
                LightEnergy = 0f,
                // An empty or dark slot is hidden (Task 26b): Godot clusters every VISIBLE omni light by its range and
                // runs light_compute for it on every fragment inside, energy 0 or not — a range-0 source is 4096 m.
                Visible = false,
            };
            AddChild(_lamps[i]);
            _near[i] = new OmniLight3D
            {
                Name = $"Near{i}",
                ShadowEnabled = false,
                LightNegative = true,
                OmniAttenuation = 2f,
                OmniRange = 1f,
                LightEnergy = 0f,
                Visible = false,
            };
            AddChild(_near[i]);
            _spots[i] = new SpotLight3D
            {
                Name = $"Spot{i}",
                ShadowEnabled = false,
                SpotAttenuation = 2f,
                SpotRange = 1f,
                LightEnergy = 0f,
                Visible = false,
            };
            AddChild(_spots[i]);
        }
    }

    /// <summary>
    /// Paket 3 D1: the world's <c>light_budget</c> (null = unset: today's six nearest, no pools) under the graphics
    /// option's cap (low 6 / medium 16 / high 32).
    /// </summary>
    public void SetBudget(int? worldBudget, int cap)
    {
        _budget = worldBudget is { } b ? Math.Min(b, Math.Max(1, cap)) : null;
        State.Budget = _heldBudget ?? _budget;
    }

    private int? _budget, _heldBudget;

    /// <summary>
    /// The bench switch <c>budget-6</c>: this budget whatever <see cref="SetBudget"/> asks for meanwhile (between atmosphere
    /// zones it asks at every border); null = back to the last one asked for.
    /// </summary>
    public int? HeldBudget
    {
        get => _heldBudget;
        set
        {
            _heldBudget = value;
            State.Budget = value ?? _budget;
        }
    }

    /// <summary>
    /// 0…1, how strong the light pools on the ground are: between atmosphere zones the share of those that set a budget
    /// (the others show no pools), so they grow in instead of appearing at the border. A held budget shows them fully.
    /// </summary>
    public double PoolShare { get; set; } = 1;

    /// <summary>Paket 3: the spot twins of the slots.</summary>
    public IReadOnlyList<SpotLight3D> Spots => _spots;

    /// <summary>How many light pools are shown this frame.</summary>
    public int PoolsShown { get; private set; }

    /// <summary>The flicker phases are random like the browser's; the check seeds them.</summary>
    public void Seed(int seed) => _rng = new Random(seed);

    public IReadOnlyList<OmniLight3D> Lamps => _lamps;

    /// <summary>The near-field twins of the omni slots.</summary>
    public IReadOnlyList<OmniLight3D> NearTwins => _near;

    /// <summary>The source's first halo (a one-flame lamp's only one).</summary>
    public MeshInstance3D? HaloOf(string handle)
    {
        var all = HalosOf(handle);
        return all.Count > 0 ? all[0] : null;
    }

    /// <summary>Every halo of the registration, one per light point (of every lamp of a split light).</summary>
    public IReadOnlyList<MeshInstance3D> HalosOf(string handle)
    {
        if (!_handles.TryGetValue(handle, out var lamps)) return Array.Empty<MeshInstance3D>();
        var list = new List<MeshInstance3D>();
        foreach (var (id, _) in lamps)
            if (_halos.TryGetValue(id, out var h)) list.AddRange(h);
        return list;
    }

    /// <summary>Where flame <paramref name="k"/> of a lamp at <paramref name="pos"/> glows (the lamp itself without points).</summary>
    private static Vector3 FlamePosition(ScenePropLight light, Vector3 pos, int k)
        => k < light.Points.Length ? pos + new Vector3((float)light.Points[k].X, (float)light.Points[k].Y, (float)light.Points[k].Z) : pos;

    /// <summary>
    /// <c>register(light, pos, room_id)</c>: independent of any mesh (a failed model still emits light); a source with a
    /// <c>glow_m</c> gets one halo per light point, a quad of 2·glow_m that always faces the camera. Paket 3: a light split
    /// into lamps registers one source per lamp (intensity / n, its own flames) under one handle; a spot's direction is
    /// turned by <paramref name="frame"/> (the location's rotation; null = the world frame). Returns the handle.
    /// </summary>
    public string Register(ScenePropLight light, Vector3 pos, string roomKey, Basis? frame = null)
    {
        var dir = PropLights.SpotDirection(light.DirDeg, light.PitchDeg);
        var d = new Vector3((float)dir.X, (float)dir.Y, (float)dir.Z);
        if (frame is { } b) d = (b.Orthonormalized() * d).Normalized();
        var worldDir = new CoreVec3(d.X, d.Y, d.Z);
        if (light.Lamps.Length > 1)
        {
            int n = light.Lamps.Length;
            var lamps = new (string, Vector3)[n];
            for (int i = 0; i < n; i++)
            {
                var lamp = light.Lamps[i];
                var delta = new Vector3((float)(lamp.Offset.X - light.Offset.X), (float)(lamp.HeightM - light.HeightM),
                                        (float)(lamp.Offset.Z - light.Offset.Z));
                var part = light with
                {
                    Intensity = light.Intensity / n, Points = lamp.Points, Offset = lamp.Offset, HeightM = lamp.HeightM,
                    Lamps = Array.Empty<ScenePropLamp>(),
                };
                lamps[i] = (RegisterOne(part, pos + delta, roomKey, worldDir), delta);
            }
            _handles[lamps[0].Item1] = lamps;
            return lamps[0].Item1;
        }
        var id = RegisterOne(light, pos, roomKey, worldDir);
        _handles[id] = new[] { (id, Vector3.Zero) };
        return id;
    }

    private string RegisterOne(ScenePropLight light, Vector3 pos, string roomKey, CoreVec3 dir)
    {
        var id = State.Register(light, new CoreVec3(pos.X, pos.Y, pos.Z), roomKey, _rng.NextDouble() * Math.PI * 2, dir);
        if (light.GlowM > 0)
        {
            var halos = new MeshInstance3D[PropLights.FlameCount(light)];
            for (int k = 0; k < halos.Length; k++)
            {
                halos[k] = new MeshInstance3D
                {
                    Name = k == 0 ? "Halo" + id : $"Halo{id}_{k}",
                    Mesh = new QuadMesh { Size = new Vector2((float)(2 * light.GlowM), (float)(2 * light.GlowM)) },
                    MaterialOverride = HaloMaterial(light.Color),
                    CastShadow = GeometryInstance3D.ShadowCastingSetting.Off,
                    Position = FlamePosition(light, pos, k),
                };
                AddChild(halos[k]);
            }
            _halos[id] = halos;
        }
        return id;
    }

    /// <summary>Paket 5: the registration's own brightness now (flicker × night gain, its first lamp); null = unknown.</summary>
    public double? FactorOf(string handle)
        => _handles.TryGetValue(handle, out var lamps) && lamps.Length > 0 ? State.FactorOf(lamps[0].Id) : null;

    /// <summary>Paket 5: every lamp of the registration dark (true) or back (false).</summary>
    public void Mute(string handle, bool muted)
    {
        if (!_handles.TryGetValue(handle, out var lamps)) return;
        foreach (var (id, _) in lamps) State.Mute(id, muted);
    }

    /// <summary>Paket 6: the registration shines in the colour (null = its own) and brightness of a moving picture.</summary>
    public void Drive(string handle, Color? colour, double gain)
    {
        if (!_handles.TryGetValue(handle, out var lamps)) return;
        string? hex = colour is { } c ? "#" + c.Clamp().ToHtml(false) : null;
        foreach (var (id, _) in lamps) State.Drive(id, hex, gain);
    }

    /// <summary>The registration's OWN colour (its light spec's), whatever drives it now; null = unknown.</summary>
    public string? ColourOf(string handle)
        => _handles.TryGetValue(handle, out var lamps) && lamps.Length > 0 ? State.LightOf(lamps[0].Id)?.Color : null;

    public void Move(string handle, Vector3 pos)
    {
        if (!_handles.TryGetValue(handle, out var lamps)) return;
        foreach (var (id, delta) in lamps) MoveOne(id, pos + delta);
    }

    /// <summary>Paket 6: the spot's direction (unit) and its height over the ground now.</summary>
    public void Aim(string handle, Vector3 dir, double dropM)
    {
        if (!_handles.TryGetValue(handle, out var lamps)) return;
        foreach (var (id, _) in lamps) State.Aim(id, new CoreVec3(dir.X, dir.Y, dir.Z), dropM);
    }

    private void MoveOne(string id, Vector3 pos)
    {
        State.Move(id, new CoreVec3(pos.X, pos.Y, pos.Z));
        if (_halos.TryGetValue(id, out var halos) && State.LightOf(id) is { } light)
            for (int k = 0; k < halos.Length; k++)
                if (IsInstanceValid(halos[k])) halos[k].Position = FlamePosition(light, pos, k);
    }

    /// <summary><c>remove()</c>: once; the halos and light pools (this source's own materials) go with it.</summary>
    public void Remove(string handle)
    {
        if (!_handles.Remove(handle, out var lamps)) return;
        foreach (var (id, _) in lamps) RemoveOne(id);
    }

    private void RemoveOne(string id)
    {
        if (!State.Remove(id)) return;
        if (_pools.Remove(id, out var pool) && IsInstanceValid(pool)) pool.QueueFree();
        if (_halos.Remove(id, out var halos))
            foreach (var halo in halos)
                if (IsInstanceValid(halo)) halo.QueueFree();
    }

    /// <summary>
    /// <c>update(dt, focus, night, visibleRooms)</c>: the 5 Hz selection, the fades, the flicker and the fire colour on the
    /// six lamps; every halo shown under the room/night gate at the flicker × night-gain opacity.
    /// </summary>
    public void Tick(double dt, Vector3 focus, double night, ISet<string> visibleRooms, ViewCone? view = null)
    {
        if (!Visible) return;
        var (slots, halos) = State.Update(dt, new CoreVec3(focus.X, focus.Y, focus.Z), night, visibleRooms, view);
        LastSlots = slots;
        for (int i = 0; i < _lamps.Length; i++)
        {
            var s = slots[i];
            var lamp = _lamps[i];
            var spot = _spots[i];
            bool isSpot = s.Kind == "spot";
            if (s.SourceId.Length == 0 || isSpot)
            {
                lamp.LightEnergy = 0f;
                if (lamp.Visible) lamp.Visible = false;
                if (_near[i].Visible) _near[i].Visible = false;
            }
            if (s.SourceId.Length == 0 || !isSpot)
            {
                spot.LightEnergy = 0f;
                if (spot.Visible) spot.Visible = false;
            }
            if (s.SourceId.Length == 0) continue;
            var pos = new Vector3((float)s.Pos.X, (float)s.Pos.Y, (float)s.Pos.Z);
            float energy = (float)Sky.StageLight.Energy(s.Intensity);
            // Energy 0 adds exactly nothing (diffuse and specular both scale with it): no reason to cluster the lamp.
            bool lit = energy > 0f;
            if (isSpot)
            {
                spot.Position = pos;
                var dir = new Vector3((float)s.Dir.X, (float)s.Dir.Y, (float)s.Dir.Z);
                if (dir.LengthSquared() > 1e-8f)
                {
                    // A spot shines along its −Z: look along the direction (a vertical one needs another up axis).
                    var up = Mathf.Abs(dir.Normalized().Y) > 0.99f ? Vector3.Forward : Vector3.Up;
                    spot.Basis = Basis.LookingAt(dir.Normalized(), up);
                }
                spot.SpotRange = s.RangeM > 0 ? (float)s.RangeM : UnboundedRangeM;
                spot.SpotAngle = (float)Math.Clamp(s.ConeDeg / 2, 1, 89);
                spot.LightColor = LampColour(s.Colour, s.FireMix);
                spot.LightEnergy = energy;
                if (spot.Visible != lit) spot.Visible = lit;
                continue;
            }
            lamp.Position = pos;
            lamp.OmniRange = s.RangeM > 0 ? (float)s.RangeM : UnboundedRangeM;
            lamp.LightColor = LampColour(s.Colour, s.FireMix);
            lamp.LightEnergy = energy;
            if (lamp.Visible != lit) lamp.Visible = lit;
            // The reach comes from the lamp's own brightness: a flicker or a fade must not make the patch breathe.
            var near = _near[i];
            double reach = State.LightOf(s.SourceId) is { } own ? PropLights.NearRangeM(own.Intensity, s.RangeM, own.GlowM) : 0;
            bool takes = lit && reach > 0;
            if (takes)
            {
                near.Position = pos;
                near.OmniRange = (float)reach;
                near.LightColor = lamp.LightColor;
                near.LightEnergy = energy * (float)PropLights.NearShare;
            }
            if (near.Visible != takes) near.Visible = takes;
        }
        TickPools();
        foreach (var h in halos)
        {
            if (!_halos.TryGetValue(h.SourceId, out var list) || h.Index >= list.Length) continue;
            var halo = list[h.Index];
            if (!IsInstanceValid(halo)) continue;
            halo.Visible = h.Visible;
            if (halo.MaterialOverride is StandardMaterial3D m)
            {
                var c = State.ColourOf(h.SourceId) is { } hex ? ParseColour(hex) : m.AlbedoColor;
                m.AlbedoColor = new Color(c.R, c.G, c.B, (float)h.Opacity);
            }
        }
    }

    /// <summary>
    /// Paket 3 D7: one decal per source in <see cref="LightPoolState.Pools"/> — the radial map as emission only, the light's
    /// colour, projected straight down from the source over its drop + 1 m; every other decal hidden.
    /// </summary>
    private void TickPools()
    {
        var shown = new HashSet<string>();
        foreach (var p in State.Pools)
        {
            if (State.ViewOf(p.SourceId) is not { } v || State.LightOf(p.SourceId) is not { } light) continue;
            if (PropLights.PoolShape(v.Kind, v.Dir, v.RangeM, v.DropM) is not { } shape) continue;
            if (!_pools.TryGetValue(p.SourceId, out var decal) || !IsInstanceValid(decal))
            {
                decal = new Decal
                {
                    Name = "Pool" + p.SourceId,
                    TextureEmission = PoolTexture(),
                    AlbedoMix = 0f,
                    Modulate = ParseColour(light.Color),
                    CullMask = 0xFFFFF,
                };
                AddChild(decal);
                _pools[p.SourceId] = decal;
            }
            decal.Modulate = ParseColour(State.ColourOf(p.SourceId) ?? light.Color);
            float depth = (float)(v.DropM + 1) * 2f;
            decal.Size = new Vector3((float)(2 * shape.Radius), depth, (float)(2 * shape.Radius));
            decal.Position = new Vector3((float)(v.Pos.X + shape.Dx), (float)v.Pos.Y, (float)(v.Pos.Z + shape.Dz));
            // M1: what the real light would put on the ground there, faded against the slot (opacity = flicker × night
            // gain × (1 − slot gain)) — the hand-over between a real light and its pool keeps the brightness.
            double ahead = Math.Sqrt(shape.Dx * shape.Dx + shape.Dz * shape.Dz);
            decal.EmissionEnergy = (float)(PropLights.PoolRadiance(light.Intensity, v.RangeM, v.DropM, ahead) * p.Opacity * (_heldBudget is null ? PoolShare : 1));
            decal.UpperFade = 0.3f;
            decal.LowerFade = 0.3f;
            if (!decal.Visible) decal.Visible = true;
            shown.Add(p.SourceId);
        }
        foreach (var (id, decal) in _pools)
            if (!shown.Contains(id) && IsInstanceValid(decal) && decal.Visible) decal.Visible = false;
        PoolsShown = shown.Count;
    }

    /// <summary>The pool's map: a soft radial falloff (white centre → black edge), shared.</summary>
    public static GradientTexture2D PoolTexture()
    {
        if (_poolTexture is not null) return _poolTexture;
        var g = new Gradient();
        g.SetColor(0, new Color(1, 1, 1, 1));
        g.AddPoint(0.55f, new Color(0.35f, 0.35f, 0.35f, 1));
        g.SetColor(g.GetPointCount() - 1, new Color(0, 0, 0, 1));
        _poolTexture = new GradientTexture2D
        {
            Gradient = g, Width = 128, Height = 128, Fill = GradientTexture2D.FillEnum.Radial,
            FillFrom = new Vector2(0.5f, 0.5f), FillTo = new Vector2(1f, 0.5f),
        };
        return _poolTexture;
    }

    /// <summary>The light colour, leaning towards the fire dip colour in LINEAR space (three lerps its working colours).</summary>
    public static Color LampColour(string hex, double fireMix)
    {
        var c = ParseColour(hex);
        if (fireMix <= 0) return c;
        var lin = c.SrgbToLinear().Lerp(ParseColour(PropLights.FireColour).SrgbToLinear(), (float)fireMix);
        return lin.LinearToSrgb();
    }

    private static Color ParseColour(string hex) => Color.HtmlIsValid(hex) ? Color.FromHtml(hex) : Colors.White;

    /// <summary>The halo look: the shared radial map, additive, unshaded, a billboard, no depth write (SpriteMaterial).</summary>
    private static StandardMaterial3D HaloMaterial(string hex) => new()
    {
        ShadingMode = BaseMaterial3D.ShadingModeEnum.Unshaded,
        BillboardMode = BaseMaterial3D.BillboardModeEnum.Enabled,
        Transparency = BaseMaterial3D.TransparencyEnum.Alpha,
        BlendMode = BaseMaterial3D.BlendModeEnum.Add,
        DepthDrawMode = BaseMaterial3D.DepthDrawModeEnum.Disabled,
        AlbedoTexture = HaloTexture(),
        AlbedoColor = ParseColour(hex),
        CullMode = BaseMaterial3D.CullModeEnum.Disabled,
    };

    /// <summary>The 64 px radial gradient, white → transparent over the radius (lightPool.ts <c>texture()</c>), shared.</summary>
    public static GradientTexture2D HaloTexture()
    {
        if (_haloTexture is not null) return _haloTexture;
        var g = new Gradient();
        g.SetColor(0, new Color(1, 1, 1, 1));
        g.SetColor(1, new Color(1, 1, 1, 0));
        _haloTexture = new GradientTexture2D
        {
            Gradient = g, Width = 64, Height = 64, Fill = GradientTexture2D.FillEnum.Radial,
            FillFrom = new Vector2(0.5f, 0.5f), FillTo = new Vector2(1f, 0.5f),
        };
        return _haloTexture;
    }
}
