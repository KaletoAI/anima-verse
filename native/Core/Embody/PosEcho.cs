namespace AnimaNative.Embody;

public sealed record PositionOrigin(string Session, long Seq);

/// <summary>
/// Task 47 (E7-T2): posEcho.ts answer ownership; embody.json. The echo ring went in plan E4 (decision 5b): a row with
/// an origin never moves the avatar (<see cref="ServerPoint"/>). The journey driver state machine (PLAYER / SERVER /
/// CANCELLING, the suppressed journey) went in plan E6 Task 4: the avatar's own journey is a travel order the order
/// player draws, and a walk key gives it up through <c>/play/travel/cancel</c> (decision 9).
/// </summary>
public static class PosEcho
{
    /// <summary>An answer applies when its report was sent at or after the answer floor.</summary>
    public static bool AnswerApplies(long seq, long floor) => seq >= floor;
}
