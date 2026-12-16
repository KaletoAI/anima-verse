using System;

namespace AnimaNative.Figures;

/// <summary>
/// Real-time NeDO cloth time-stepper combining <see cref="NedoClothNet"/> and <see cref="NedoClothEnergy"/>.
/// Godot-free; driven per frame by <c>ClothSimModifier</c> or verified directly in <c>native/tests</c>.
/// </summary>
public sealed class NedoClothSim
{
    public const float DefaultInitialScale = 1e-4f;
    public const float DefaultMaxLogScale = -3.5f;

    private readonly NedoClothNet _net;
    private readonly NedoClothEnergy _energy;
    private readonly NedoClothNet.Workspace _ws;
    private readonly bool[] _pinned;
    private readonly float[] _positions;
    private readonly float[] _velocity;
    private readonly float[] _inertial;
    private readonly float[] _current;
    private readonly float[] _grad;
    private readonly float[] _lastGrad;
    private readonly float[] _lastUpd;
    private readonly float[] _upd;
    private readonly float[] _logScale = new float[3];

    public NedoClothEnergy.Config Config { get; }
    public int Iterations { get; set; } = 4;
    public float MaxLogScale { get; set; } = DefaultMaxLogScale;
    public ReadOnlySpan<float> Positions => _positions;
    public float[] PositionsArray => _positions;
    public ReadOnlySpan<bool> Pinned => _pinned;

    public NedoClothSim(NedoClothNet net, ReadOnlySpan<float> restPositions, ReadOnlySpan<int> faces,
                        ReadOnlySpan<bool> pinned, NedoClothEnergy.Config? config = null)
    {
        _net = net;
        Config = config ?? new NedoClothEnergy.Config();
        _energy = new NedoClothEnergy(restPositions, faces, Config.Density, Config.EdgeKe);
        int n = _energy.VertexCount;
        _ws = net.CreateWorkspace(n);
        _pinned = pinned.ToArray();
        _positions = restPositions.ToArray();
        _velocity = new float[n * 3];
        _inertial = new float[n * 3];
        _current = new float[n * 3];
        _grad = new float[n * 3];
        _lastGrad = new float[n * 3];
        _lastUpd = new float[n * 3];
        _upd = new float[n * 3];
        ResetHistory();
    }

    public void ResetHistory()
    {
        Array.Clear(_lastGrad);
        Array.Clear(_lastUpd);
        float init = MathF.Log(DefaultInitialScale);
        _logScale[0] = init; _logScale[1] = init; _logScale[2] = init;
    }

    public void Reset(ReadOnlySpan<float> positions)
    {
        positions.CopyTo(_positions);
        Array.Clear(_velocity);
        ResetHistory();
    }

    /// <summary>
    /// Advance the cloth by one simulation step: updates pinned vertices to <paramref name="pinTargets"/>
    /// (full <c>N*3</c> skinned positions; only pinned indices are read), runs <see cref="Iterations"/>
    /// learned optimizer steps against <paramref name="capsules"/>, and updates velocities.
    /// </summary>
    public void Step(ReadOnlySpan<float> pinTargets, ReadOnlySpan<NedoClothEnergy.Capsule> capsules)
    {
        int n = _energy.VertexCount;
        float dt = Config.Dt;
        float damping = Config.DampingRate > 0f ? MathF.Exp(-Config.DampingRate * dt) : 1.0f;
        float velScale = dt * damping;

        // Save start-of-step positions & predict inertial targets
        Array.Copy(_positions, _current, n * 3);
        for (int i = 0; i < n; i++)
        {
            int i3 = i * 3;
            if (_pinned[i])
            {
                _positions[i3] = pinTargets[i3];
                _positions[i3 + 1] = pinTargets[i3 + 1];
                _positions[i3 + 2] = pinTargets[i3 + 2];
                _inertial[i3] = pinTargets[i3];
                _inertial[i3 + 1] = pinTargets[i3 + 1];
                _inertial[i3 + 2] = pinTargets[i3 + 2];
            }
            else
            {
                _inertial[i3] = _positions[i3] + velScale * _velocity[i3];
                _inertial[i3 + 1] = _positions[i3 + 1] + velScale * _velocity[i3 + 1];
                _inertial[i3 + 2] = _positions[i3 + 2] + velScale * _velocity[i3 + 2];
                _positions[i3] = _inertial[i3];
                _positions[i3 + 1] = _inertial[i3 + 1];
                _positions[i3 + 2] = _inertial[i3 + 2];
            }
        }

        ResetHistory();
        for (int iter = 0; iter < Iterations; iter++)
        {
            _energy.ComputeGradients(_positions, _inertial, _current, capsules, Config, _grad);
            _net.Step(_grad, _lastGrad, _lastUpd, _logScale, _pinned,
                      _energy.GraphNeighbors, _energy.GraphRowPtr, MaxLogScale, _ws, _upd);
            for (int i = 0; i < n; i++)
            {
                int i3 = i * 3;
                if (_pinned[i])
                {
                    _lastGrad[i3] = 0f; _lastGrad[i3 + 1] = 0f; _lastGrad[i3 + 2] = 0f;
                    _lastUpd[i3] = 0f; _lastUpd[i3 + 1] = 0f; _lastUpd[i3 + 2] = 0f;
                }
                else
                {
                    _positions[i3] += _upd[i3];
                    _positions[i3 + 1] += _upd[i3 + 1];
                    _positions[i3 + 2] += _upd[i3 + 2];
                    _lastGrad[i3] = _grad[i3]; _lastGrad[i3 + 1] = _grad[i3 + 1]; _lastGrad[i3 + 2] = _grad[i3 + 2];
                    _lastUpd[i3] = _upd[i3]; _lastUpd[i3 + 1] = _upd[i3 + 1]; _lastUpd[i3 + 2] = _upd[i3 + 2];
                }
            }
        }

        // Update velocities
        float invDt = 1.0f / dt;
        for (int i = 0; i < n; i++)
        {
            int i3 = i * 3;
            if (_pinned[i])
            {
                _velocity[i3] = 0f; _velocity[i3 + 1] = 0f; _velocity[i3 + 2] = 0f;
            }
            else
            {
                _velocity[i3] = (_positions[i3] - _current[i3]) * invDt;
                _velocity[i3 + 1] = (_positions[i3 + 1] - _current[i3 + 1]) * invDt;
                _velocity[i3 + 2] = (_positions[i3 + 2] - _current[i3 + 2]) * invDt;
            }
        }
    }
}
