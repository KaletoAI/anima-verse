using System;
using System.Collections.Generic;
using Godot;

namespace AnimaNative.World;

/// <summary>
/// The bodies of the vehicles in the air (Paket 6 stage 5), built from boxes and ellipsoids: nose along +z, y up, the origin at their
/// middle. UV2.x names the part for <see cref="FlightLayer.BodyCode"/>: 0 painted hull, 1 dark parts, 2 glass, 3 white lamp, 4 red lamp,
/// 5 / 6 the flashing lamps, 7 rotor disc, 8 thruster, 9 lit cabin. The second mesh holds a quad per lamp that always faces the eye.
/// </summary>
public static class FlightMeshes
{
    private static readonly Dictionary<string, (ArrayMesh Body, ArrayMesh Glow)> Built = new();

    private sealed class Maker
    {
        private readonly SurfaceTool _st = new();
        private readonly SurfaceTool _glow = new();
        public Maker()
        {
            _st.Begin(Mesh.PrimitiveType.Triangles);
            _glow.Begin(Mesh.PrimitiveType.Triangles);
        }

        private void Tri(Vector3 a, Vector3 b, Vector3 c, Vector3 na, Vector3 nb, Vector3 nc, float kind, (Vector3 Middle, float Radius)? disc = null)
        {
            // Godot's front face is clockwise.
            if ((b - a).Cross(c - a).Dot(na + nb + nc) > 0) (b, c, nb, nc) = (c, b, nc, nb);
            foreach (var (p, n) in new[] { (a, na), (b, nb), (c, nc) })
            {
                _st.SetNormal(n);
                _st.SetUV(disc is { } d ? new Vector2(p.X - d.Middle.X, p.Z - d.Middle.Z) / d.Radius : new Vector2(p.Z, p.Y));
                _st.SetUV2(new Vector2(kind, 0));
                _st.AddVertex(p);
            }
        }

        public void Box(Vector3 centre, Vector3 size, float kind, float yawDeg = 0)
        {
            var turn = new Basis(Vector3.Up, Mathf.DegToRad(yawDeg));
            for (int axis = 0; axis < 3; axis++)
                foreach (int side in new[] { -1, 1 })
                {
                    int u = (axis + 1) % 3, w = (axis + 2) % 3;
                    Vector3 P(int iu, int iw)
                    {
                        var q = Vector3.Zero;
                        (q[axis], q[u], q[w]) = (side * size[axis] / 2, iu * size[u] / 2, iw * size[w] / 2);
                        return centre + turn * q;
                    }
                    var n = Vector3.Zero;
                    n[axis] = side;
                    n = turn * n;
                    Tri(P(-1, -1), P(1, -1), P(1, 1), n, n, n, kind);
                    Tri(P(-1, -1), P(1, 1), P(-1, 1), n, n, n, kind);
                }
        }

        public void Ball(Vector3 centre, Vector3 radii, float kind, int around = 14, int along = 9)
        {
            (Vector3 P, Vector3 N) At(int i, int j)
            {
                double a = 2 * Math.PI * i / around, b = Math.PI * j / along;
                var unit = new Vector3((float)(Math.Sin(b) * Math.Cos(a)), (float)(Math.Sin(b) * Math.Sin(a)), (float)Math.Cos(b));
                return (centre + unit * radii, (unit / radii).Normalized());
            }
            for (int j = 0; j < along; j++)
                for (int i = 0; i < around; i++)
                {
                    var (a, b, c, d) = (At(i, j), At(i + 1, j), At(i + 1, j + 1), At(i, j + 1));
                    if (j > 0) Tri(a.P, b.P, c.P, a.N, b.N, c.N, kind);
                    if (j < along - 1) Tri(a.P, c.P, d.P, a.N, c.N, d.N, kind);
                }
        }

        public void Disc(Vector3 centre, float radius, float kind)
        {
            const int n = 20;
            for (int i = 0; i < n; i++)
            {
                Vector3 P(int k) => centre + new Vector3(radius * MathF.Cos(MathF.Tau * k / n), 0, radius * MathF.Sin(MathF.Tau * k / n));
                Tri(centre, P(i), P(i + 1), Vector3.Up, Vector3.Up, Vector3.Up, kind, (centre, radius));
            }
        }

        /// <summary>A lamp: a small ball and its glow, a quad of <paramref name="glow"/> metres round it.</summary>
        public void Lamp(Vector3 at, float radius, float glow, float kind)
        {
            Ball(at, Vector3.One * radius, kind, 8, 5);
            foreach (var (u, v) in new[] { (0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1) })
            {
                _glow.SetNormal(Vector3.Up);
                _glow.SetUV(new Vector2(u, v));
                _glow.SetUV2(new Vector2(kind, glow));
                _glow.AddVertex(at);
            }
        }

        public (ArrayMesh, ArrayMesh) Done() => (_st.Commit(), _glow.Commit());
    }

    public static (ArrayMesh Body, ArrayMesh Glow) Of(string kind)
    {
        if (Built.TryGetValue(kind, out var have) && GodotObject.IsInstanceValid(have.Body)) return have;
        var m = new Maker();
        switch (kind)
        {
            case "air_car": Car(m); break;
            case "blimp": Blimp(m); break;
            default: Drone(m, kind == "police_drone" ? 1.4f : 1f, kind == "police_drone"); break;
        }
        return Built[kind] = m.Done();
    }

    private static void Drone(Maker m, float k, bool police)
    {
        m.Ball(Vector3.Zero, new Vector3(.15f, .075f, .24f) * k, 0);
        m.Ball(new Vector3(0, -.08f, .12f) * k, Vector3.One * .055f * k, 2, 10, 6);
        foreach (int x in new[] { -1, 1 })
        {
            foreach (int z in new[] { -1, 1 })
            {
                var hub = new Vector3(.33f * x, .03f, .33f * z) * k;
                m.Box(hub / 2, new Vector3(.035f, .03f, .5f) * k, 1, x * z * 45);
                m.Ball(hub, new Vector3(.045f, .05f, .045f) * k, 1, 8, 5);
                m.Disc(hub + new Vector3(0, .06f, 0) * k, .2f * k, 7);
            }
            m.Box(new Vector3(.14f * x, -.15f, 0) * k, new Vector3(.02f, .02f, .36f) * k, 1);
            m.Box(new Vector3(.12f * x, -.1f, 0) * k, new Vector3(.02f, .1f, .03f) * k, 1);
        }
        m.Lamp(new Vector3(0, 0, .25f) * k, .025f * k, .5f * k, 3);
        if (police)
        {
            m.Box(new Vector3(0, .09f, -.02f) * k, new Vector3(.24f, .03f, .06f) * k, 1);
            m.Lamp(new Vector3(-.09f, .12f, -.02f) * k, .035f * k, .9f * k, 5);
            m.Lamp(new Vector3(.09f, .12f, -.02f) * k, .035f * k, .9f * k, 6);
        }
        else
        {
            m.Lamp(new Vector3(0, 0, -.25f) * k, .02f * k, .45f * k, 4);
            m.Lamp(new Vector3(0, .085f, 0) * k, .02f * k, .7f * k, 5);
        }
    }

    private static void Car(Maker m)
    {
        m.Ball(new Vector3(0, 0, 0), new Vector3(1, .42f, 2.4f), 0, 20, 14);
        m.Ball(new Vector3(0, .3f, .15f), new Vector3(.72f, .42f, 1.25f), 2, 18, 10);
        m.Box(new Vector3(0, .1f, -2.05f), new Vector3(1.7f, .06f, .4f), 0);
        foreach (int x in new[] { -1, 1 })
        {
            foreach (int z in new[] { -1, 1 })
            {
                m.Ball(new Vector3(.92f * x, -.12f, 1.3f * z), new Vector3(.24f, .24f, .5f), 1, 12, 8);
                m.Disc(new Vector3(.92f * x, -.37f, 1.3f * z), .17f, 8);
            }
            m.Lamp(new Vector3(.5f * x, 0, 2.08f), .08f, 1.1f, 3);
            m.Lamp(new Vector3(.62f * x, .1f, -2.25f), .06f, .8f, 4);
        }
    }

    private static void Blimp(Maker m)
    {
        m.Ball(Vector3.Zero, new Vector3(5.5f, 5.5f, 20), 0, 32, 24);
        m.Ball(new Vector3(0, -5.9f, 2), new Vector3(1.3f, 1.1f, 4.2f), 9, 16, 10);
        m.Box(new Vector3(0, -5.2f, 2), new Vector3(1.4f, .7f, 5), 1);
        foreach (int s in new[] { -1, 1 })
        {
            m.Box(new Vector3(4.2f * s, 0, -16.2f), new Vector3(5.2f, .25f, 4.6f), 0);
            m.Box(new Vector3(0, 4.2f * s, -16.2f), new Vector3(.25f, 5.2f, 4.6f), 0);
            m.Ball(new Vector3(2.4f * s, -5.4f, -1), new Vector3(.5f, .5f, 1.2f), 1, 10, 6);
            m.Box(new Vector3(1.4f * s, -5.3f, -1), new Vector3(1.8f, .15f, .4f), 1);
            m.Lamp(new Vector3(6.8f * s, 0, -16), .15f, 4, s < 0 ? 4 : 3);
        }
        m.Lamp(new Vector3(0, 5.6f, 0), .18f, 5, 5);
        m.Lamp(new Vector3(0, -7.1f, 2), .18f, 5, 5);
    }
}
