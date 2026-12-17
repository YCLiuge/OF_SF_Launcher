using System.Diagnostics;
using Chat.Client;
using DrawGuessModule;
using DrawGuessModule.Core;
using OFAndroidRealm.ModEdition;

namespace DrawGuessModule
{
    // Observe only. State still has to cross the author's BOARD and GAME client.
    internal sealed partial class MainLogic
    {
        internal GameSnapshot? State => _view;
        internal bool Joined => _room != null;
        internal bool Bound(string id, string room) => _boards.TryGetValue(id, out var board)
            && board.Room == room && board.RoomInstance.Length > 0 && board.Placement.Yaw == 42;
        internal string Status => _notice;
    }
}

internal static class BoardCheck
{
    public static async Task Run(ChatClient pc, ChatClient phone, CancellationToken token)
    {
        using var desktop = new MainLogic();
        desktop.Start();
        using var mobile = new PaintingSession(new MobileBoardConnection(phone, "123", token));
        async Task Until(Func<bool> done, string stage)
        {
            var clock = Stopwatch.StartNew();
            do
            {
                desktop.Update();
                mobile.Tick();
                if (done()) return;
                await Task.Delay(10, token);
            } while (clock.Elapsed.TotalSeconds < 5);
            throw new TimeoutException(stage + " / " + desktop.Status + " / " + mobile.Notice);
        }
        desktop.Update();
        desktop.Command("dg connect local");
        if (!pc.IsConnected || !desktop.Status.Contains("123")) throw new InvalidDataException("relay must stay connected");
        mobile.Place(new SceneBoardPlacement { X = 1, Y = 2, Z = 3, Yaw = 42 });
        mobile.Enter(true, "gallery");
        await Until(() => mobile.IsHost && desktop.Bound(phone.SessionId, "gallery"), "mobile easel");
        desktop.Command("dg join gallery Android");
        await Until(() => mobile.View?.Players.Count == 2 && desktop.State?.Players.Count == 2, "PC joins Android");
        mobile.Submit("start");
        await Until(() => desktop.State?.Phase == "choosing", "Android draws first");
        mobile.Submit("word", "风筝");
        await Until(() => desktop.State?.Phase == "playing", "word chosen");
        if (desktop.State!.Word != null) throw new InvalidDataException("secret leaked to PC guest");
        mobile.Paint(new DrawingOperation { X2 = 88, Y2 = 65, NewStroke = true });
        await Until(() => desktop.State?.ReplayCount == 1, "Android stroke acknowledged");
        desktop.Command("dg guess 风筝");
        await Until(() => desktop.State?.Phase == "reveal" && desktop.State.Word == "风筝", "PC guessed");
        mobile.Submit("next");
        await Until(() => desktop.State?.Phase == "choosing" && desktop.State.DrawerId == pc.SessionId, "rotate");
        desktop.Command("dg word 星星");
        await Until(() => desktop.State?.Phase == "playing" && desktop.State.Word == "星星", "PC word");
        if (mobile.View!.Word != null) throw new InvalidDataException("secret leaked to Android host UI");
        desktop.Command("dg draw line 5 6 42 85 FF0000 3 1");
        await Until(() => mobile.Picture?.Count == 1 && mobile.Picture[0].X2 == 42, "PC guest stroke");
        mobile.Submit("guess", "星星");
        await Until(() => desktop.State?.Phase == "reveal" && desktop.State.Word == "星星", "Android guessed");
        mobile.Leave();
        await Until(() => mobile.Room == null && !desktop.Joined, "host closes guest room");
        desktop.Command("dg board");
        await Until(() => mobile.Count == 2, "PC easel added beside Android easel");
        desktop.Dispose();
        await Until(() => mobile.Count == 1, "unload immediately removes the PC easel");
        if (!pc.IsConnected || !phone.IsConnected) throw new InvalidDataException("closing a room disconnected a peer");
        Console.WriteLine("PASS Android easel and GAME host, PC guest, private words, strokes, guesses, rotation, close and unload");
    }
}
