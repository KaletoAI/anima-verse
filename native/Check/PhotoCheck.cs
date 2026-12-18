using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Overview;
using AnimaNative.Photo;
using AnimaNative.Scene;
using AnimaNative.Ui;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>Offline production camera/lifecycle/HTTP/bridge check. Dummy renderer substitutes only readback pixels.</summary>
public static class PhotoCheck
{
    public static async Task<string> RunAsync(Node3D host,string fixtures)
    {
        int checks=0;
        void Is(string name,bool value) { checks++; if (!value) throw new InvalidOperationException("photo "+name); }
        var source=new FixtureSource(Path.Combine(fixtures,"placement"),fixtures);
        var world=new Node3D { Name="PhotoCheckWorld" }; host.AddChild(world);
        var builder=new WorldBuilder(source,_=>{},strict:true);
        var vp=new SubViewport { Size=new(1600,900), HandleInputLocally=true }; host.AddChild(vp);
        var cam=new OverviewCamera { Current=true }; vp.AddChild(cam); cam.SetProcess(false);
        var visibleLayer=new CanvasLayer(); host.AddChild(visibleLayer);
        var hiddenLayer=new CanvasLayer { Visible=false }; host.AddChild(hiddenLayer);
        var loose=new Label { Text="not in shot" }; host.AddChild(loose);
        var marker=new Node3D { Name="PhotoMarker" }; world.AddChild(marker);
        var hiddenMarker=new Node3D { Visible=false }; world.AddChild(hiddenMarker);
        var extraMarkers=new List<Node3D> { marker,hiddenMarker };
        var hud=new HudInputProbe(); host.AddChild(hud);
        var messages=new List<JsonObject>(); hud.MessageProbe=json=>messages.Add(JsonNode.Parse(json)!.AsObject());
        var shotLogs=new List<string>();
        using var transport=new UploadFixture();
        using var api=new AnimaApi("http://fixture.invalid",transport); api.AdoptSession("fixture-session");
        var photo=new PhotoMode { Camera=cam, Markers=()=>extraMarkers,
            View=()=>PhotoView.Build(new(0,3,0),new(0,0,-1),new(1,0,0),new(0,1,0),90,2,.2,100,[new("Tess Vale",new(0,3,-10)),new("outside",new(-18,3,-10)),new("edge",new(-10,3,-10))],1),
            Upload=async (bytes,ct)=> { Is("restore before upload", !cam.Photo.Active && visibleLayer.Visible && !hiddenLayer.Visible); return await api.UploadPhotoAsync(bytes,ct); },
            Screenshot=hud.OpenScreenshotPhoto, Toast=message=>hud.SendUi("toast",message,true), Log=shotLogs.Add,
            Readback=()=> {
                Is("frame has no overlays", !visibleLayer.Visible && !hiddenLayer.Visible && !loose.Visible && !marker.Visible && !hiddenMarker.Visible);
                return Image.CreateEmpty(3000,1500,false,Image.Format.Rgb8);
            }
        };
        host.AddChild(photo);
        InputEventKey KeyEvent(Key key,bool pressed=true,bool echo=false)=>new() { Keycode=key,Pressed=pressed,Echo=echo };
        async Task Settle(Task task)
        {
            ulong until=Time.GetTicksMsec()+10000;
            while (!task.IsCompleted && Time.GetTicksMsec()<until)
            {
                RenderingServer.ForceDraw();
                await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            }
            Is("async deadline", task.IsCompleted); await task;
        }
        FigureManager? figures=null;
        var main=new Main();
        try
        {
            await builder.BuildAsync(world,"Inn");
            figures=new FigureManager(source,builder.Height!,_=>{},strict:true) {
                AutoTick=false,ClipFit=ClipFitMode.OnDemandSync,Slots=()=>builder.Slots };
            world.AddChild(figures); await figures.InitAsync();
            var node=JsonNode.Parse(builder.FirstMap!.Value.GetRawText())!;
            node["characters"]=new JsonArray(
                new JsonObject { ["name"]="Tess Vale",["location_id"]="loc-inn",["room_id"]="r-hall",["height_cm"]=170,
                    ["pos"]=new JsonObject { ["x"]=64,["z"]=128 } },
                new JsonObject { ["name"]="Demo Walker",["height_cm"]=170,["pos"]=new JsonObject { ["x"]=80,["z"]=140 } });
            node["avatar"]="Tess Vale";
            using var map=JsonDocument.Parse(node.ToJsonString());
            await figures.Apply(map.RootElement); await figures.EnsurePool();
            var avatar=figures.Figures["Tess Vale"]; var npc=figures.Figures["Demo Walker"];
            var steering=new PlayerSteering(figures,builder); steering.SetActive(true);
            using var position=new AvatarPositionController(figures,builder,steering,api);
            position.SetActive(true,map.RootElement);
            var inn=builder.Slots["loc-inn"]; inn.Fade.Snap(1);
            builder.SetLevel("loc-inn",0);
            const BindingFlags flags=BindingFlags.NonPublic|BindingFlags.Instance;
            void Field(string name,object value)=>typeof(Main).GetField(name,flags)!.SetValue(main,value);
            Field("_photo",photo); Field("_camera",cam); Field("_figures",figures); Field("_playerSteering",steering);
            Field("_avatarPosition",position); Field("_builder",builder);
            PhotoView MainView() => (PhotoView)typeof(Main).GetMethod("CurrentPhotoView",flags)!.Invoke(main,null)!;
            // Datum 4 plus a flat lattice at 302 cm = 7.02. Without a lattice the browser
            // uses roomAt's smallest rectangle: the hall centre is 4.056875 (fixture README).
            var lattice=new PlacedSurface("photo-floor",new(new(0,0),0,0,2,"xz"),
                new(2,new(-1,-1),2,2,[302,302,302,302],new(-1,0,-1),new(1,1,1),new(2,1,2)),0,1,"r-loft");
            inn.Stands.Surfaces.Add(lattice);
            builder.SetLevel("loc-inn",1);
            Is("shown-storey floor under camera",Math.Abs(builder.PhotoFloorY(new(64,10,128))-7.02)<1e-6);
            Is("floor above camera uses room fallback",Math.Abs(builder.PhotoFloorY(new(64,5,128))-4.056875)<1e-6);
            inn.Stands.Surfaces.Remove(lattice);
            builder.SetLevel("loc-inn",0);
            cam.LookAtFromPosition(avatar.Lens+new Vector3(0,0,10),avatar.Lens);
            Is("live head/eye feeds framing",MainView().visible.Any(v=>v.name==avatar.CharacterName && Math.Abs(v.screen_x-.5)<1e-5));
            bool bodyVisible=avatar.Body!.Visible; avatar.Body.Visible=false;
            Is("hidden body is not a subject",MainView().visible.All(v=>v.name!=avatar.CharacterName)); avatar.Body.Visible=bodyVisible;
            var travelLine=new TravelLine(new[]{(0d,0d),(1d,1d)},(_,_)=>0); figures.AddChild(travelLine); avatar.TravelLine=travelLine;
            var realMarkers=((IEnumerable<Node3D>)typeof(Main).GetMethod("PhotoMarkers",flags)!.Invoke(main,null)!).ToList();
            Is("travel lines and door/boundary markers discovered",realMarkers.Contains(travelLine)
                && (inn.Storeys.DoorMarks is null || realMarkers.Contains(inn.Storeys.DoorMarks))
                && (inn.Storeys.BoundaryMarks is null || realMarkers.Contains(inn.Storeys.BoundaryMarks)));
            photo.Changed=active=> {
                if (active) typeof(Main).GetMethod("PhotoChanged",flags)!.Invoke(main,new object[] { true });
                else { figures.PhotoMode=false; builder.PhotoMode=false; position.Suspended=false; }
            };

            Is("typing blocks F2", !photo.HandleInput(KeyEvent(Key.F2),true) && !photo.Active);
            Is("modified F2 ignored", !photo.HandleInput(new InputEventKey { Keycode=Key.F2,Pressed=true,CtrlPressed=true },false));
            foreach (string mode in new[]{"overview","follow","first person"})
            {
                cam.Follow=null; cam.ZoomCap=cam.ZoomFloor=null; cam.Control.ResetFirstPerson();
                cam.JumpTo(new(10,2,20),40); cam.Control.Yaw=.3; cam.Control.TargetYaw=.6; cam.Control.PitchOffset=7;
                if (mode!="overview")
                {
                    cam.Follow=()=>new Vec3(10,3.598,20); cam.ZoomCap=34; cam.ZoomFloor=.8; cam.NearPitchDeg=8;
                    if (mode=="first person") { cam.Control.Dist=cam.Control.TargetDist=.8; cam.Step(.1); cam.Step(.1); }
                }
                cam.SetChatBox(new HudRect(1000,0,600,900)); cam.Step(.05);
                cam.FlyTo(new(13,4,21),mode=="first person"?.8:12); // preserve a running fly too.
                var state=cam.Control.Save(); var follow=cam.Follow; var shift=cam.ViewShiftPx;
                var transform=cam.Transform; var projection=cam.GetCameraProjection(); bool first=cam.FirstPerson;
                var hiddenState=ControlState(cam.Control);
                Is(mode+" enter",photo.HandleInput(KeyEvent(Key.F2),false) && photo.Active && !photo.Free);
                photo.HandleInput(KeyEvent(Key.F2,echo:true),false); Is(mode+" repeat ignored",photo.Active);
                Is(mode+" F3 in photo ignored",!photo.HandleInput(KeyEvent(Key.F3),false) && photo.Active && !photo.Free);
                Is(mode+" HUD hidden",!visibleLayer.Visible && !loose.Visible);
                photo.HandleInput(KeyEvent(Key.W),false); cam.Step(.1);
                cam.FlyTo(new(100,100,100),80);
                cam.ZoomTo(new(100,100,100));
                Is(mode+" free camera moved",cam.Transform!=transform && !cam.FirstPerson);
                Is(mode+" camera arithmetic sleeps",cam.Control.Save()==state && cam.Follow==follow && cam.ViewShiftPx==shift && ControlState(cam.Control)==hiddenState);
                var before=avatar.Position; double beforeYaw=avatar.Yaw, beforeClip=avatar.ClipTime;
                var beforeNpc=npc.Position; npc.Target=npc.Position+new Vector3(2,0,0);
                avatar.Target=avatar.Position+new Vector3(2,0,0);
                typeof(Main).GetMethod("StepPlayerSteering",flags)!.Invoke(main,new object[]{.1});
                typeof(Main).GetMethod("TickEmbody",flags)!.Invoke(main,null);
                figures.Tick(.1);
                Is(mode+" avatar holds, NPC runs",avatar.Position==before && npc.Position!=beforeNpc);
                Is(mode+" avatar animates without turning",avatar.Yaw==beforeYaw && double.IsFinite(avatar.ClipTime) && Math.Abs(avatar.ClipTime-beforeClip)>1e-4);
                Is(mode+" no position reports",transport.Paths.Count==0 && !position.Channel.CanReport());
                Is(mode+" open/storey stay",inn.Open && inn.LevelFilter==0);
                photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=true },false);
                int clicks=0; void Click(Vector2 _)=>clicks++;
                cam.Clicked+=Click;
                photo.HandleInput(KeyEvent(Key.Escape),false);
                cam._UnhandledInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=false });
                cam.Clicked-=Click;
                Is(mode+" late release is not a click",clicks==0);
                Is(mode+" exact camera restore",cam.Transform==transform && cam.GetCameraProjection()==projection && cam.FirstPerson==first
                    && cam.Control.Save()==state && cam.Follow==follow && cam.ViewShiftPx==shift && ControlState(cam.Control)==hiddenState);
                Is(mode+" HUD restore",visibleLayer.Visible && !hiddenLayer.Visible && loose.Visible);
                Is(mode+" keys released",cam.Control.KeysDown.Count==0 && cam.Photo.Keys.Count==0);
            }

            // The real post-draw boundary; freshly streamed markers/layers are included.
            photo.Enter();
            photo.HandleInput(new InputEventKey { Keycode=Key.Space,Pressed=true,CtrlPressed=true },false);
            Is("modified Space does not shoot",!photo.Busy);
            var lateLayer=new CanvasLayer(); host.AddChild(lateLayer);
            var lateMarker=new Node3D(); world.AddChild(lateMarker); extraMarkers.Add(lateMarker);
            photo.HandleInput(KeyEvent(Key.Space),false); var pending=photo.Pending;
            photo.HandleInput(KeyEvent(Key.Space),false);
            await Settle(pending);
            Is("one upload, multipart JPEG",transport.Paths.SequenceEqual(new[]{"/chat/me/upload-image"}) && transport.ValidJpeg);
            Is("late overlays restore",lateLayer.Visible && lateMarker.Visible && !hiddenMarker.Visible);
            Is("session retained",api.SessionToken()=="fixture-session");
            var shot=messages.Single(m=>m["name"]?.GetValue<string>()=="openScreenshotPhoto");
            Is("bridge v4 id/url/view", shot["v"]!.GetValue<int>()==4 && shot["kind"]!.GetValue<string>()=="ui"
                && shot["args"]![0]!["imageId"]!.GetValue<string>()=="fixture/id"
                && shot["args"]![0]!["imageUrl"]!.GetValue<string>()=="/chat/me/upload-image/fixture%2Fid"
                && shot["args"]![0]!["view"]!["visible"]![0]!["screen_x"]!.GetValue<double>()==.5);

            messages.Clear(); transport.Paths.Clear(); transport.Fail=true;
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false); photo.HandleInput(KeyEvent(Key.Space),false); await Settle(photo.Pending);
            Is("upload failure toasts once after restore", !photo.Active && visibleLayer.Visible && messages.Count(m=>m["name"]!.GetValue<string>()=="toast")==1
                && messages.All(m=>m["name"]!.GetValue<string>()!="openScreenshotPhoto"));

            messages.Clear(); transport.Paths.Clear(); transport.Fail=false;
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false); photo.HandleInput(KeyEvent(Key.Escape),false);
            await Settle(photo.Pending);
            Is("capture cancellation is silent",transport.Paths.Count==0 && messages.Count==0 && photo.Active && !photo.Selecting);
            photo.HandleInput(KeyEvent(Key.Escape),false);

            transport.Hold=new TaskCompletionSource();
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false); photo.HandleInput(KeyEvent(Key.Space),false);
            ulong deadline=Time.GetTicksMsec()+10000;
            while (transport.Paths.Count==0 && Time.GetTicksMsec()<deadline)
            {
                RenderingServer.ForceDraw();
                await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame);
            }
            Is("upload starts outside photo",transport.Paths.Count==1 && !photo.Active && photo.Busy);
            photo.HandleInput(KeyEvent(Key.F2),false); transport.Hold.SetResult(); await Settle(photo.Pending);
            Is("pending upload cancelled silently",messages.Count==0 && !photo.Active);

            messages.Clear(); transport.Paths.Clear(); transport.Hold=null;
            var readback=photo.Readback;
            photo.Readback=()=>throw new InvalidOperationException("fixture capture failure");
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false); photo.HandleInput(KeyEvent(Key.Space),false); await Settle(photo.Pending);
            Is("capture error restores and toasts",!photo.Active && visibleLayer.Visible && transport.Paths.Count==0
                && messages.Count(m=>m["name"]!.GetValue<string>()=="toast")==1);
            messages.Clear();
            photo.Readback=()=> { photo.Cancel(); return Image.CreateEmpty(10,10,false,Image.Format.Rgb8); };
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false); photo.HandleInput(KeyEvent(Key.Space),false); await Settle(photo.Pending);
            Is("cancel during readback/encoding is silent",!photo.Active && transport.Paths.Count==0 && messages.Count==0);
            photo.Readback=readback;
            Is("one metric line per requested shot",shotLogs.Count==6 && shotLogs.All(line=>line.Contains("bytes, visible=") && line.Contains("upload=")));

            messages.Clear(); transport.Paths.Clear();
            photo.Enter(); photo.HandleInput(KeyEvent(Key.Space),false);
            await SettleSelection();
            Is("Space freezes without upload",photo.Selecting && photo.Busy && transport.Paths.Count==0);
            var frozen=cam.Transform;var display=photo.GetViewport().GetVisibleRect().Size;
            photo.HandleInput(KeyEvent(Key.W),false);
            photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=true,Position=display*.25f },false);
            photo.HandleInput(new InputEventMouseMotion { Position=display*.75f,Relative=display*.5f },false);
            cam.Step(.1);Is("selection blocks look and flight",cam.Transform==frozen);
            // Display size is renderer-dependent; original pixels are 3000x1500. Central half => 1500x750.
            transport.ExpectedWidth=1500;transport.ExpectedHeight=750;
            photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=false,Position=display*.75f },false);
            await Settle(photo.Pending);
            Is($"crop JPEG native resolution (actual {transport.ActualWidth}x{transport.ActualHeight}, display {photo.GetViewport().GetVisibleRect().Size})",transport.ValidJpeg && transport.Paths.Count==1);
            var cropView=messages.Single(m=>m["name"]!.GetValue<string>()=="openScreenshotPhoto")["args"]![0]!["view"]!;
            Is("crop view excludes outside",cropView["visible"]!.AsArray().Select(v=>v!["name"]!.GetValue<string>()).SequenceEqual(new[]{"Tess Vale","edge"}));
            Is("crop view normalized and camera adjusted",Math.Abs(cropView["visible"]![1]!["screen_x"]!.GetValue<double>())<1e-9
                && Math.Abs(cropView["camera"]!["fov_deg"]!.GetValue<double>()-53.13010235415598)<1e-9);

            foreach (var size in new[]{Vector2.Zero,new Vector2(display.X*.01f,display.Y*.4f)})
            {
                messages.Clear();transport.Paths.Clear();transport.ExpectedWidth=2048;transport.ExpectedHeight=1024;
                photo.Enter();photo.HandleInput(KeyEvent(Key.Space),false);await SettleSelection();
                photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=true,Position=display*.1f },false);
                photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=false,Position=display*.1f+size },false);
                await Settle(photo.Pending);Is("click/small drag whole JPEG",transport.ValidJpeg && transport.Paths.Count==1);
            }
            foreach (var key in new[]{Key.Escape,Key.F2})
            {
                messages.Clear();transport.Paths.Clear();
                photo.Enter();photo.HandleInput(KeyEvent(Key.Space),false);await SettleSelection();
                photo.HandleInput(key==Key.Escape?KeyEvent(Key.Escape):KeyEvent(Key.F2),false);await Settle(photo.Pending);
                Is("selection cancel returns to flying",photo.Active && !photo.Selecting && !photo.Busy && transport.Paths.Count==0 && messages.Count==0);
                photo.HandleInput(KeyEvent(Key.Space),false);await SettleSelection();
                photo.HandleInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=true,Position=display*.1f },false);
                photo.HandleInput(KeyEvent(Key.Escape),false);await Settle(photo.Pending);
                photo.HandleInput(KeyEvent(Key.Escape),false);Is("second Escape leaves",!photo.Active);
                int picks=0;void Pick(Vector2 _) => picks++;
                cam.Clicked+=Pick;cam._UnhandledInput(new InputEventMouseButton { ButtonIndex=MouseButton.Left,Pressed=false });cam.Clicked-=Pick;
                Is("late selection release never picks",picks==0);
            }

            async Task SettleSelection()
            {
                ulong until=Time.GetTicksMsec()+10000;
                while (!photo.SelectionReady && Time.GetTicksMsec()<until)
                { RenderingServer.ForceDraw();await host.ToSignal(host.GetTree(),SceneTree.SignalName.ProcessFrame); }
                Is("selection ready deadline",photo.SelectionReady);
            }

            // Free camera (F3): same flight and avatar hold, HUD/markers stay visible, no capture on Space.
            messages.Clear(); transport.Paths.Clear();
            Is("typing blocks F3",!photo.HandleInput(KeyEvent(Key.F3),true) && !photo.Active && !photo.Free);
            Is("modified F3 ignored",!photo.HandleInput(new InputEventKey { Keycode=Key.F3,Pressed=true,CtrlPressed=true },false) && !photo.Active);
            var freeState=cam.Control.Save(); var freeFollow=cam.Follow; var freeShift=cam.ViewShiftPx;
            var freeTransform=cam.Transform; var freeProjection=cam.GetCameraProjection(); bool freeFirst=cam.FirstPerson;
            var freeHidden=ControlState(cam.Control);
            Is("F3 enters free camera",photo.HandleInput(KeyEvent(Key.F3),false) && photo.Active && photo.Free);
            photo.HandleInput(KeyEvent(Key.F3,echo:true),false); Is("F3 repeat ignored",photo.Active && photo.Free);
            photo._Process(.1); RenderingServer.ForceDraw();
            Is("free camera keeps canvas and markers visible",visibleLayer.Visible && !hiddenLayer.Visible && loose.Visible
                && lateLayer.Visible && marker.Visible && lateMarker.Visible && !hiddenMarker.Visible);
            var hint=photo.GetNode<CanvasLayer>("PhotoHint").GetChildren().OfType<Label>().Single();
            Is("free camera hint",hint.Visible && hint.Text==$"Free camera · WASD move · Q/E down/up · Drag to look · Wheel speed {cam.Photo.Speed:0.0#} m/s · Shift ×3 · F3/Esc leave");
            Is("F2 inside free camera ignored",!photo.HandleInput(KeyEvent(Key.F2),false) && photo.Active && photo.Free);
            Is("Space in free camera not consumed and no shot",!photo.HandleInput(KeyEvent(Key.Space),false) && !photo.Busy && !photo.Selecting && transport.Paths.Count==0);
            // X is left to the scene only while the section view is offered (worldmap client_features).
            photo.SectionViewKey=false;
            Is("X in free camera is the camera's while the section view is not offered",photo.HandleInput(KeyEvent(Key.X),false) && photo.Free);
            photo.SectionViewKey=true;
            Is("X in free camera is left to the scene while the section view is offered",!photo.HandleInput(KeyEvent(Key.X),false) && photo.Free);
            photo.SectionViewKey=false;
            var savedNpc=npc.Position; npc.SnapTo(avatar.Position+new Vector3(2,0,0)); npc.Target=npc.Position+new Vector3(1,0,0);
            avatar.Target=avatar.Position+new Vector3(2,0,0); avatar.Face=avatar.Position+new Vector3(0,0,2);
            var freeAvatarPos=avatar.Position; double freeAvatarYaw=avatar.Yaw, freeAvatarClip=avatar.ClipTime;
            photo.HandleInput(KeyEvent(Key.W),false); cam.Step(.1);
            typeof(Main).GetMethod("StepPlayerSteering",flags)!.Invoke(main,new object[]{.1});
            typeof(Main).GetMethod("TickEmbody",flags)!.Invoke(main,null);
            figures.Tick(.1);
            Is("free camera flies and avatar animates in place",cam.Transform!=freeTransform && avatar.Position==freeAvatarPos
                && avatar.Yaw==freeAvatarYaw && Math.Abs(avatar.ClipTime-freeAvatarClip)>1e-4);
            avatar.Face=null; npc.SnapTo(savedNpc);
            Is("F3 leaves free camera",photo.HandleInput(KeyEvent(Key.F3),false) && !photo.Active && !photo.Free);
            Is("F3 exact camera restore",cam.Transform==freeTransform && cam.GetCameraProjection()==freeProjection && cam.FirstPerson==freeFirst
                && cam.Control.Save()==freeState && cam.Follow==freeFollow && cam.ViewShiftPx==freeShift && ControlState(cam.Control)==freeHidden);
            Is("re-enter free camera for Esc",photo.HandleInput(KeyEvent(Key.F3),false) && photo.Active && photo.Free);
            Is("Esc leaves free camera",photo.HandleInput(KeyEvent(Key.Escape),false) && !photo.Active && !photo.Free);

            // Real HUD input precedence even without CEF: Escape cannot fall through to exitEmbodied.
            int exits=0; hud.Handlers["exitEmbodied"]=_=>exits++; hud.SetState("mode","embodied");
            hud.ScenePhotoInput=input=>photo.HandleInput(input,hud.Ui.Typing);
            photo.Enter(); hud._Input(KeyEvent(Key.Escape)); Is("HUD Escape belongs to photo",!photo.Active && exits==0);
            hud._Input(KeyEvent(Key.F3)); Is("HUD F3 enters free camera",photo.Active && photo.Free);
            hud._Input(KeyEvent(Key.Escape)); Is("HUD Escape leaves free camera",!photo.Active && !photo.Free && exits==0);
            hud.Ui.Apply(new JsonObject { ["typing"]=true });
            hud._Input(KeyEvent(Key.F2)); Is("HUD typing blocks toggle",!photo.Active);
            hud._Input(KeyEvent(Key.F3)); Is("HUD typing blocks F3 toggle",!photo.Active && !photo.Free);
            hud.Ui.Apply(new JsonObject { ["typing"]=false });

            // The real input path of the free camera: the HUD overlay (ScenePhotoInput) and Main._Input both offer every
            // event to Main.HandlePhotoInput. Godot calls _Input from the last child of the root to the first and stops at a
            // handled event, then the camera's _UnhandledInput: the overlay comes first in a fresh process, Main first after
            // a scene reload (character switch, back to the title), because the overlay outlives the scene.
            var (probe,page,probeViewport)=HudInputProbe.Attached(host);
            var mainInput=(Func<InputEvent,bool>)Delegate.CreateDelegate(typeof(Func<InputEvent,bool>),main,
                typeof(Main).GetMethod("HandlePhotoInput",flags)!);
            var hudField=typeof(Main).GetField("_hud",flags)!;
            var overHud=photo.OverHud;
            try
            {
                hudField.SetValue(main,probe);
                probe.ScenePhotoInput=mainInput;
                photo.OverHud=pos=>probe.IsOverHud(pos);
                // One HUD panel along the left edge, 300 px wide.
                probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(new JsonObject { ["x"]=0.0,["y"]=0.0,["w"]=300.0,["h"]=900.0 }) });
                var router=(MouseRouter)typeof(HudOverlay).GetField("_router",flags)!.GetValue(probe)!;
                InputEventMouseButton Button(bool pressed,Vector2 at)=>new() { ButtonIndex=MouseButton.Left,Pressed=pressed,Position=at,GlobalPosition=at };
                InputEventMouseMotion Motion(Vector2 at,Vector2 relative)=>new() { Position=at,GlobalPosition=at,Relative=relative };
                bool mainFirst=true;
                void Deliver(InputEvent e)
                {
                    HudInputProbe.ResetHandled(probeViewport);
                    bool handled;
                    if (mainFirst)
                    {
                        handled=mainInput(e);
                        if (!handled) { probe._Input(e); handled=probeViewport.IsInputHandled(); }
                    }
                    else
                    {
                        probe._Input(e); handled=probeViewport.IsInputHandled();
                        if (!handled) handled=mainInput(e);
                    }
                    if (!handled) cam._UnhandledInput(e);
                }
                foreach (bool first in new[]{true,false})
                {
                    mainFirst=first;
                    string order=mainFirst ? "Main first" : "overlay first";
                    page.Mouse.Clear(); router.Reset();
                    Deliver(KeyEvent(Key.F3)); Deliver(KeyEvent(Key.F3,false));
                    Is(order+": F3 enters the free camera",photo.Active && photo.Free);
                    // Problem 2: a room-scale free camera. Start speed 1 m/s; one 40 px drag turns it once, by 40 x 0.0025 = 0.1 rad.
                    Is(order+$": free camera starts at 1 m/s (got {cam.Photo.Speed})",cam.Photo.Speed==1);
                    double yaw0=cam.Photo.Yaw;
                    Deliver(Button(true,new(800,450))); Deliver(Motion(new(840,450),new(40,0))); Deliver(Button(false,new(840,450)));
                    Is(order+$": a 40 px drag turns the free camera once by 0.1 rad (got {yaw0-cam.Photo.Yaw})",Math.Abs(yaw0-cam.Photo.Yaw-0.1)<1e-12);
                    // Problem 1: a click on a HUD panel while the free camera runs.
                    Deliver(Button(true,new(100,100))); Deliver(Button(false,new(100,100)));
                    Is(order+$": the HUD click reaches the page both ways (got {string.Join(",",page.Mouse)})",page.Mouse.SequenceEqual(new[]{"left_down","left_up"}));
                    Is(order+$": the pointer capture ends with the click (got {router.Capture})",router.Capture is null);
                    Deliver(KeyEvent(Key.F3)); Deliver(KeyEvent(Key.F3,false));
                    Is(order+": F3 leaves the free camera",!photo.Active);
                    var orbit=CameraMath.OrbitStep(cam.Control.TargetYaw,cam.Control.PitchOffset,40,0,cam.Control.FirstPerson);
                    Deliver(Button(true,new(800,450))); Deliver(Motion(new(840,450),new(40,0))); Deliver(Button(false,new(840,450)));
                    Is(order+$": after the free camera a 40 px drag turns the view by one orbit step (target yaw {cam.Control.TargetYaw}, want {orbit.TargetYaw})",
                        cam.Control.TargetYaw==orbit.TargetYaw && page.Mouse.Count==2);
                }

                // Problem 4: the section view window keeps clear of the HUD's panels and moves by its title bar — through the
                // same input path, in the free camera. Main builds it (client_features); it moves into the probe's 1600 x 900
                // viewport. Window 420 x 320, margin 16: BR (1164, 564), TR (1164, 16), BL (16, 564).
                var sectionField=typeof(Main).GetField("_sectionView",flags)!;
                var atField=typeof(Main).GetField("_sectionViewAt",flags)!;
                using var offered=JsonDocument.Parse("""{"client_features":["section_view"]}""");
                using var withdrawn=JsonDocument.Parse("""{"client_features":[]}""");
                main.ApplyClientFeatures(offered.RootElement);
                var section=(SectionViewWindow)sectionField.GetValue(main)!;
                main.RemoveChild(section); probeViewport.AddChild(section);
                try
                {
                    // A people list in the bottom-right corner (x 1200..1600, y 500..900) covers BR => TR.
                    probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(
                        new JsonObject { ["x"]=0.0,["y"]=0.0,["w"]=300.0,["h"]=900.0 },
                        new JsonObject { ["x"]=1200.0,["y"]=500.0,["w"]=400.0,["h"]=400.0 }) });
                    section.UpdatePlacement();
                    Is($"section view avoids the HUD panel in the bottom-right (at {section.WindowPosition})",section.Corner==SectionCorner.TopRight && section.WindowPosition==new Vector2(1164,16));
                    probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(new JsonObject { ["x"]=0.0,["y"]=0.0,["w"]=300.0,["h"]=900.0 }) });
                    section.UpdatePlacement();
                    Is("section view stays in its free corner when the panel goes (no hop)",section.WindowPosition==new Vector2(1164,16));
                    probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(new JsonObject { ["x"]=1100.0,["y"]=0.0,["w"]=500.0,["h"]=900.0 }) });
                    section.UpdatePlacement();
                    Is($"section view leaves a covered corner for the next free one (at {section.WindowPosition})",section.Corner==SectionCorner.BottomLeft && section.WindowPosition==new Vector2(16,564));
                    probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(new JsonObject { ["x"]=0.0,["y"]=0.0,["w"]=300.0,["h"]=300.0 }) });
                    section.UpdatePlacement();
                    // The drag needs a showing window; no pair runs here, so it is shown by hand.
                    section.Visible=true;
                    page.Mouse.Clear(); router.Reset();
                    foreach (bool first in new[]{true,false})
                    {
                        mainFirst=first;
                        string order=mainFirst ? "Main first" : "overlay first";
                        Deliver(KeyEvent(Key.F3)); Deliver(KeyEvent(Key.F3,false));
                        Is(order+": F3 enters the free camera for the drag",photo.Free);
                        var from=section.WindowPosition; double yaw=cam.Photo.Yaw;
                        var grab=from+new Vector2(50,10);
                        Deliver(Button(true,grab)); Deliver(Motion(grab+new Vector2(300,-200),new(300,-200))); Deliver(Button(false,grab+new Vector2(300,-200)));
                        Is(order+$": the title bar drags the window by (300, -200) (from {from} to {section.WindowPosition})",
                            section.WindowPosition==from+new Vector2(300,-200) && section.ManualPosition==section.WindowPosition);
                        Is(order+": the drag neither turns the free camera nor reaches the page",cam.Photo.Yaw==yaw && page.Mouse.Count==0 && router.Capture is null);
                        Is(order+": Main keeps the dragged place for the session",(Vector2?)atField.GetValue(main)==section.WindowPosition);
                        // Below the title bar the window lets the mouse through: the free camera looks.
                        var body=section.WindowPosition+new Vector2(50,100);
                        Deliver(Button(true,body)); Deliver(Motion(body+new Vector2(40,0),new(40,0))); Deliver(Button(false,body+new Vector2(40,0)));
                        Is(order+$": the window body is click-through (free camera turned {yaw-cam.Photo.Yaw})",Math.Abs(yaw-cam.Photo.Yaw-0.1)<1e-12 && section.WindowPosition==from+new Vector2(300,-200));
                        Deliver(KeyEvent(Key.F3)); Deliver(KeyEvent(Key.F3,false));
                        Is(order+": F3 leaves after the drag",!photo.Active);
                    }
                    // A manual place wins over the corner when the panels change; it is kept on the screen.
                    var kept=section.WindowPosition;
                    probe.Ui.Apply(new JsonObject { ["hitRects"]=new JsonArray(new JsonObject { ["x"]=0.0,["y"]=0.0,["w"]=1600.0,["h"]=200.0 }) });
                    section.UpdatePlacement();
                    Is("a dragged window ignores the automatic corner",section.WindowPosition==kept);
                    // Withdrawn and offered again (the same session): the new window comes back where it was dragged.
                    main.ApplyClientFeatures(withdrawn.RootElement);
                    main.ApplyClientFeatures(offered.RootElement);
                    var again=(SectionViewWindow)sectionField.GetValue(main)!;
                    Is("a rebuilt window keeps the dragged place",!ReferenceEquals(again,section) && again.ManualPosition==kept);
                    main.RemoveChild(again); again.Bind(null); again.Free();
                }
                finally
                {
                    sectionField.SetValue(main,null);
                    if (GodotObject.IsInstanceValid(section) && !section.IsQueuedForDeletion()) { section.Bind(null); section.GetParent()?.RemoveChild(section); section.Free(); }
                    atField.SetValue(main,null);
                }
            }
            finally
            {
                photo.OverHud=overHud; probe.ScenePhotoInput=null; hudField.SetValue(main,null);
                probeViewport.Free();
            }
            lateLayer.Free();
            return $"photo_cases={checks} jpeg=2048x1024 multipart=1 bridge=1 (dummy readback pixels)";
        }
        catch (Exception e)
        {
            GD.PrintErr($"photo after {checks} checks: {e}");
            throw;
        }
        finally
        {
            photo.Cancel(); photo.Free(); main.Free(); hud.Free();
            visibleLayer.Free(); hiddenLayer.Free(); loose.Free(); vp.Free();
            world.Free(); builder.Models?.FreeAll();
        }
    }

    private static string ControlState(OverviewControl control)
    {
        // Include private fly progression, follow sample and first-person dwell/hysteresis state.
        var values=new List<string>();
        void Read(object obj)
        {
            foreach (var field in obj.GetType().GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic))
            {
                if (field.Name is "_keys" or "_orbiting" or "_moved" or "_orbitLast" or "_orbitStart") continue;
                object? value=field.GetValue(obj);
                if (value is not null && field.Name=="_firstPersonZoom") Read(value);
                else values.Add(field.Name+"="+value);
            }
        }
        Read(control); return string.Join(";",values);
    }

    private sealed class UploadFixture : HttpMessageHandler
    {
        public List<string> Paths { get; } = new();
        public bool Fail, ValidJpeg;
        public int ExpectedWidth=2048,ExpectedHeight=1024,ActualWidth,ActualHeight;
        public TaskCompletionSource? Hold;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken ct)
        {
            Paths.Add(request.RequestUri!.AbsolutePath);
            if (request.Method!=HttpMethod.Post || request.RequestUri.AbsolutePath!="/chat/me/upload-image"
                || request.RequestUri.Query!="?purpose=scene_photo"
                || request.Content is not MultipartFormDataContent multi) throw new InvalidOperationException("expected multipart player upload");
            var file=multi.Single(); var bytes=await file.ReadAsByteArrayAsync(ct);
            using var decoded=new Image();
            ValidJpeg=file.Headers.ContentDisposition!.Name!.Trim('"')=="file"
                && file.Headers.ContentDisposition.FileName!.Trim('"')=="photo.jpg"
                && file.Headers.ContentType!.MediaType=="image/jpeg" && bytes[0]==255 && bytes[1]==216
                && decoded.LoadJpgFromBuffer(bytes)==Error.Ok && decoded.GetWidth()==ExpectedWidth && decoded.GetHeight()==ExpectedHeight;
            ActualWidth=decoded.GetWidth();ActualHeight=decoded.GetHeight();
            if (Hold is not null) await Hold.Task.WaitAsync(ct);
            return new(Fail?HttpStatusCode.RequestEntityTooLarge:HttpStatusCode.OK) {
                Content=new StringContent(Fail?"{\"detail\":\"fixture upload limit\"}":"{\"image_id\":\"fixture/id\"}") };
        }
    }
}
