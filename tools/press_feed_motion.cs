// Native compound press and servo feed; shared transport follows shaper_motion.cs.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using SolidWorks.Interop.sldworks;
using SolidWorks.Interop.swmotionstudy;

class PressFeedMotion {
 static string root,output,native,assembly,pending,stateFile;
 static JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16000000};
 static Dictionary<string,object> state=new Dictionary<string,object>();
 static Dictionary<string,object> parameters;
 static double P(string key){return Convert.ToDouble(parameters[key]);}
 static string Sha(string p){using(var h=SHA256.Create())using(var f=File.OpenRead(p))return BitConverter.ToString(h.ComputeHash(f)).Replace("-","").ToLowerInvariant();}
 static void Record(){File.WriteAllText(stateFile,json.Serialize(state),new UTF8Encoding(false));}
 static double[] Values(object raw){var a=raw as Array;if(a==null||a.Rank!=1)throw new Exception("Missing one-dimensional native result array");var d=new double[a.Length];for(int i=0;i<d.Length;i++)d[i]=Convert.ToDouble(a.GetValue(i+a.GetLowerBound(0)));return d;}
 static double[] Read(string name,Func<object> getter){object raw=getter();var a=raw as Array;state[name+"_descriptor"]=new{is_null=raw==null,type=raw==null?null:raw.GetType().FullName,length=a==null?0:a.Length};Record();var values=Values(raw);state[name]=values;Record();return values;}
 static object Cylinder(Component2 c,double x,double y,double radius){
  foreach(object b in (object[])((PartDoc)c.GetModelDoc2()).GetBodies2(0,false))foreach(object f in (object[])((Body2)b).GetFaces()){
   var face=(Face2)f;var s=(Surface)face.GetSurface();if(!s.IsCylinder())continue;var p=Values(s.CylinderParams);
   if(Math.Abs(p[0]-x)<1e-7&&Math.Abs(p[1]-y)<1e-7&&Math.Abs(p[6]-radius)<1e-7)return c.GetCorresponding(f);
  }throw new Exception("Cylinder not found: "+c.Name2);
 }
 static MotionPlotAxisFeatureData Axis(ICosmosMotionStudyResults result,int type,int component,object entity){var a=(MotionPlotAxisFeatureData)result.CreatePlotYAxisFeatureData();a.Type=type;a.Component=component;a.Entities=new Entity[]{(Entity)entity};return a;}
 static Feature Plot(ModelDoc2 model,ICosmosMotionStudyResults result,MotionPlotFeatureData plot,MotionPlotAxisFeatureData x,MotionPlotAxisFeatureData y,string name){var existing=result.GetPlotFeatures() as object[];if(existing!=null)foreach(object o in existing){var f=(Feature)o;if(f.Name==name){model.ClearSelection2(true);if(!f.Select2(false,0)||!model.Extension.DeleteSelection2(0))throw new Exception("Stale plot deletion failed");}}model.ClearSelection2(true);var created=(Feature)result.InsertPlotFeature(plot,x,y);if(created!=null)created.Name=name;return created;}
 static void CloseOwn(ISldWorks app){var docs=app.GetDocuments() as object[];if(docs==null)return;var rows=docs.Select(o=>(ModelDoc2)o).Select(d=>Tuple.Create(d.GetPathName(),d.GetTitle(),d.GetType())).ToList();foreach(var row in rows.OrderBy(r=>r.Item3==2?0:1))if(!String.IsNullOrEmpty(row.Item1)&&Path.GetFullPath(row.Item1).StartsWith(native+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)&&app.GetOpenDocumentByName(row.Item1)!=null)app.CloseDoc(row.Item2);}
 static double[] World(ISldWorks app,Component2 c,double x,double y){var point=(MathPoint)((MathUtility)app.GetMathUtility()).CreatePoint(new double[]{x,y,0});return Values(((MathPoint)point.MultiplyTransform(c.Transform2)).ArrayData);}
 static object Health(ModelDoc2 model){var seen=new HashSet<string>();var rows=new List<object>();int mates=0,errors=0;Action<Feature> visit=null;visit=f=>{if(f==null||!seen.Add(f.GetID()+":"+f.Name))return;bool warning;int code=f.GetErrorCode2(out warning);string type=f.GetTypeName2();if(type.StartsWith("Mate")&&type!="MateGroup")mates++;if(code!=0&&!warning)errors++;rows.Add(new{name=f.Name,type=type,error_code=code,is_warning=warning});for(var c=(Feature)f.GetFirstSubFeature();c!=null;c=(Feature)c.GetNextSubFeature())visit(c);};for(var f=(Feature)model.FirstFeature();f!=null;f=(Feature)f.GetNextFeature())visit(f);if(errors>0)throw new Exception("Native feature errors");return new{healthy=true,mate_count=mates,features=rows};}
 static void Pose(ISldWorks app,Component2 component,double angle,double x,double y){double co=Math.Cos(angle),si=Math.Sin(angle);component.Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(new double[]{co,si,0,-si,co,0,0,0,1,x,y,0,1,0,0,0});}
 static Tuple<int,double> Collision(ModelDoc2 model){var m=(IInterferenceDetectionMgr)((AssemblyDoc)model).InterferenceDetectionManager;try{m.TreatCoincidenceAsInterference=false;m.IgnoreHiddenBodies=false;m.IncludeMultibodyPartInterferences=true;var a=m.GetInterferences() as object[];int count=a==null?0:a.Length;double volume=0;foreach(object raw in a??new object[0])volume+=((IInterference)raw).Volume*1e9;if(m.GetInterferenceCount()!=count)throw new Exception("Incomplete interference result");return Tuple.Create(count,volume);}finally{m.Done();}}
 static Feature[] Motors(ModelDoc2 model,IMotionStudy study){
  var raw=study.GetMotionFeatures() as object[];state["study_feature_count"]=study.GetMotionFeaturesCount();state["study_feature_array_null"]=raw==null;state["study_is_active"]=study.IsActive;
  if(raw!=null){state["motor_inventory_source"]="study";return raw.Select(o=>(Feature)o).Where(f=>f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed()).ToArray();}
  var rows=new List<Feature>();var seen=new HashSet<string>();Action<Feature> visit=null;visit=f=>{if(f==null||!seen.Add(f.GetID()+":"+f.Name))return;if(f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed())rows.Add(f);for(var child=(Feature)f.GetFirstSubFeature();child!=null;child=(Feature)child.GetNextSubFeature())visit(child);};for(var f=(Feature)model.FirstFeature();f!=null;f=(Feature)f.GetNextFeature())visit(f);state["motor_inventory_source"]="native_model_tree_fallback";Record();return rows.ToArray();
 }

 static MathTransform Matrix(ISldWorks app,double angle,double x,double y){double co=Math.Cos(angle),si=Math.Sin(angle);return (MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(new double[]{co,si,0,-si,co,0,0,0,1,x,y,0,1,0,0,0});}
 static void Home(ISldWorks app,Dictionary<string,Component2> c){
  double th=P("theta0_rad"),ax=P("r_m")*Math.Cos(th),ay=P("r_m")*Math.Sin(th),by=-P("pin_bottom_m"),sy=P("sheet_top_y_m")-P("sheet_thickness_m");
  Pose(app,c["crank"],th,0,0);Pose(app,c["rod"],Math.Atan2(by-ay,P("offset_m")-ax),ax,ay);Pose(app,c["punch"],0,P("offset_m"),by);
  Pose(app,c["upper"],0,-.1,P("sheet_top_y_m")+P("roller_radius_m"));Pose(app,c["lower"],0,-.1,sy-P("roller_radius_m"));Pose(app,c["stock"],0,-.3,sy);
 }
 static void Initial(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> c){
  var a=World(app,c["crank"],P("r_m"),0);var ar=World(app,c["rod"],0,0);var b=World(app,c["rod"],P("l_m"),0);var bp=World(app,c["punch"],0,0);var stock=World(app,c["stock"],0,0);
  double err=new[]{Math.Abs(a[0]-ar[0]),Math.Abs(a[1]-ar[1]),Math.Abs(b[0]-bp[0]),Math.Abs(b[1]-bp[1]),Math.Abs(bp[0]-P("offset_m")),Math.Abs(bp[1]+P("pin_bottom_m")),Math.Abs(stock[0]+.3),Math.Abs(stock[1]-(P("sheet_top_y_m")-P("sheet_thickness_m")))}.Max()*1000;
  state["initial_closure_mm"]=err;state["initial_points_m"]=new{A=a,B=b,stock=stock};
  if(err>.02||!c["ground"].IsFixed()||c.Any(k=>k.Key!="ground"&&k.Value.IsFixed()))throw new Exception("Initial geometry mismatch");
  state["assembly_health"]=Health(model);
 }
 static object RackEdge(Component2 c){
  foreach(object raw in (object[])((PartDoc)c.GetModelDoc2()).GetBodies2(0,false))foreach(object e in (object[])((Body2)raw).GetEdges()){
   var edge=(Edge)e;var va=(Vertex)edge.GetStartVertex();var vb=(Vertex)edge.GetEndVertex();if(va==null||vb==null)continue;
   var a=Values(va.GetPoint());var b=Values(vb.GetPoint());
   if(Math.Abs(Math.Abs(b[0]-a[0])-.4)<1e-7&&Math.Abs(a[1])<1e-7&&Math.Abs(b[1])<1e-7&&Math.Abs(a[2]+.015)<1e-7&&Math.Abs(b[2]+.015)<1e-7)return c.GetCorresponding(e);
  }throw new Exception("Stock longitudinal edge missing");
 }
 static object StockFace(Component2 c){foreach(object raw in (object[])((PartDoc)c.GetModelDoc2()).GetBodies2(0,false))foreach(object f in (object[])((Body2)raw).GetFaces()){var face=(Face2)f;if(!((Surface)face.GetSurface()).IsPlane())continue;var n=Values(face.Normal);if(n[2]>.99)return c.GetCorresponding(f);}throw new Exception("Stock +Z face missing");}
 static List<object> ProcessCollisions(ModelDoc2 model,out int unexpected){
  var m=(IInterferenceDetectionMgr)((AssemblyDoc)model).InterferenceDetectionManager;unexpected=0;var rows=new List<object>();
  try{m.TreatCoincidenceAsInterference=false;m.IgnoreHiddenBodies=false;m.IncludeMultibodyPartInterferences=true;var raw=m.GetInterferences() as object[]??new object[0];if(m.GetInterferenceCount()!=raw.Length)throw new Exception("Interference array incomplete");
   foreach(object o in raw){var hit=(IInterference)o;var names=((object[])hit.Components).Select(c=>Path.GetFileNameWithoutExtension(((Component2)c).GetPathName()).ToLowerInvariant()).OrderBy(s=>s).ToArray();bool process=names.SequenceEqual(new[]{"punch","stock"});if(!process)unexpected++;rows.Add(new{components=names,volume_mm3=hit.Volume*1e9,intentional_process_envelope=process});}return rows;
  }finally{m.Done();}
 }
 static void SweepPress(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> c){
  var ts=(double[])state["time_s"];var ys=(double[])state["punch_position_raw"];var xs=(double[])state["stock_position_raw"];foreach(double w in (double[])state["crank_omega_raw"])if(Math.Abs(w-360)>.01)throw new Exception("Sweep input speed not validated");
  var saved=c.ToDictionary(k=>k.Key,k=>Values(k.Value.Transform2.ArrayData));var rows=new List<object>();state["interference_samples"]=rows;double max=0;int processSamples=0;
  try{
   Home(app,c);Pose(app,c["punch"],0,P("offset_m")+.018,-P("pin_bottom_m"));int bad;state["interference_positive_control"]=ProcessCollisions(model,out bad);state["positive_control_unexpected_count"]=bad;Record();if(bad==0)throw new Exception("Unexpected-interference positive control failed");
   for(int i=0;i<ts.Length;i++){
    double th=P("theta0_rad")+2*Math.PI*ts[i],ax=P("r_m")*Math.Cos(th),ay=P("r_m")*Math.Sin(th),by=ys[i],sy=P("sheet_top_y_m")-P("sheet_thickness_m"),angle=(xs[i]+.3)/P("roller_radius_m");
    Pose(app,c["crank"],th,0,0);Pose(app,c["rod"],Math.Atan2(by-ay,P("offset_m")-ax),ax,ay);Pose(app,c["punch"],0,P("offset_m"),by);Pose(app,c["stock"],0,xs[i],sy);Pose(app,c["upper"],angle,-.1,P("sheet_top_y_m")+.02);Pose(app,c["lower"],-angle,-.1,sy-.02);
    var a=World(app,c["crank"],P("r_m"),0);var ar=World(app,c["rod"],0,0);var b=World(app,c["rod"],P("l_m"),0);var bp=World(app,c["punch"],0,0);var stock=World(app,c["stock"],0,0);
    double e=new[]{Math.Abs(a[0]-ar[0]),Math.Abs(a[1]-ar[1]),Math.Abs(b[0]-bp[0]),Math.Abs(b[1]-bp[1]),Math.Abs(stock[0]-xs[i]),Math.Abs(stock[1]-sy)}.Max()*1000;max=Math.Max(max,e);if(e>.02)throw new Exception("Native sweep pose closure mismatch");var hits=ProcessCollisions(model,out bad);if(hits.Count>0)processSamples++;rows.Add(new{time_s=ts[i],closure_mm=e,unexpected_count=bad,interferences=hits});if(i%20==0)Record();if(bad>0)throw new Exception("Unexpected interference at "+ts[i]);
   }
   state["interference_sample_count"]=rows.Count;state["samples_with_process_overlap"]=processSamples;state["interference_max_closure_mm"]=max;state["continuous_collision_detection"]="not_performed";
  }finally{foreach(var pair in saved)c[pair.Key].Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(pair.Value);}
  Initial(app,model,c);
 }
 static void Couplings(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> c){
  var assemblyDoc=(AssemblyDoc)model;var gf=(Feature)((AssemblyDoc)model).FeatureByName("RollerCounterRotation");var rf=(Feature)((AssemblyDoc)model).FeatureByName("RollerStripNoSlip");
  if(gf==null){var d=(IGearMateFeatureData)assemblyDoc.CreateMateData(10);d.EntitiesToMate=new DispatchWrapper[]{new DispatchWrapper(Cylinder(c["upper"],0,0,.02)),new DispatchWrapper(Cylinder(c["lower"],0,0,.02))};d.GearRatioNumerator=1;d.GearRatioDenominator=1;d.Reverse=false;gf=(Feature)assemblyDoc.CreateMate(d);if(gf==null)throw new Exception("Gear mate creation failed");gf.Name="RollerCounterRotation";}
  if(rf==null){model.ClearSelection2(true);var sm=(SelectionMgr)model.SelectionManager;var rackSelect=(SelectData)sm.CreateSelectData();rackSelect.Mark=64;var pinSelect=(SelectData)sm.CreateSelectData();pinSelect.Mark=128;
   if(!((Entity)RackEdge(c["stock"])).Select4(false,rackSelect)||!((Entity)Cylinder(c["upper"],0,0,.02)).Select4(true,pinSelect))throw new Exception("Rack/pinion marked selection failed");
   var d=(IRackPinionMateFeatureData)assemblyDoc.CreateMateData(13);d.DiameterType=0;d.DiameterVal=.04;d.Reverse=false;rf=(Feature)assemblyDoc.CreateMate(d);if(rf==null)throw new Exception("Rack mate creation failed");rf.Name="RollerStripNoSlip";model.ClearSelection2(true);}
  var probes=new List<object>();state["mechanical_coupling_probes"]=probes;
  for(int attempt=0;attempt<2;attempt++){
   Home(app,c);model.EditRebuild3();double before=World(app,c["stock"],0,0)[0];bool solved=c["upper"].SetTransformAndSolve2(Matrix(app,.1,-.1,P("sheet_top_y_m")+.02));
   var up=Values(c["upper"].Transform2.ArrayData);var low=Values(c["lower"].Transform2.ArrayData);double ua=Math.Atan2(up[1],up[0]),la=Math.Atan2(low[1],low[0]),dx=World(app,c["stock"],0,0)[0]-before;
   probes.Add(new{attempt=attempt,solve_return=solved,upper_angle_rad=ua,lower_angle_rad=la,stock_dx_m=dx,expected_dx_m=.002});Record();
   Home(app,c);model.EditRebuild3();
   if(solved&&Math.Abs(ua-.1)<1e-5&&Math.Abs(la)<1e-9&&Math.Abs(dx)<1e-9){state["mechanical_couplings_verified"]=false;state["coupling_probe_limit"]="SetTransformAndSolve2 moved input only; relationship must be verified in native Motion results";state["coupled_feature_types"]=new[]{gf.GetTypeName2(),rf.GetTypeName2()};Initial(app,model,c);return;}
   if(!solved||Math.Abs(ua-.1)>1e-5||Math.Abs(Math.Abs(la)-.1)>1e-5||Math.Abs(Math.Abs(dx)-.002)>1e-5)throw new Exception("Coupling magnitude/solve failure");
   bool gearOK=Math.Abs(la+.1)<1e-5,rackOK=Math.Abs(dx-.002)<1e-5;
   if(gearOK&&rackOK){state["mechanical_couplings_verified"]=true;Initial(app,model,c);return;}
   if(attempt==1)throw new Exception("Coupling direction did not correct");
   if(!gearOK){var d=(IGearMateFeatureData)gf.GetDefinition();d.Reverse=!d.Reverse;if(!gf.ModifyDefinition(d,model,null))throw new Exception("Gear reverse modify failed");}
   if(!rackOK){var d=(IRackPinionMateFeatureData)rf.GetDefinition();d.Reverse=!d.Reverse;if(!rf.ModifyDefinition(d,model,null))throw new Exception("Rack reverse modify failed");}
  }
 }
 static void ConfigureMotors(ModelDoc2 model,IMotionStudy study,Dictionary<string,Component2> c){
  state["set_time_zero_return"]=study.SetTime(0);if(Math.Abs(study.GetTime())>1e-9)throw new Exception("Motor edit requires actual zero time");
  Feature press=(Feature)((AssemblyDoc)model).FeatureByName("PressCrank60RPM"),servo=(Feature)((AssemblyDoc)model).FeatureByName("ServoRollCam");
  if(press==null){var face=Cylinder(c["crank"],0,0,.0061);var d=(ISimulationMotorFeatureData)study.CreateDefinition(78);d.DirectionReference=face;d.Location=face;d.RelativeComponent=c["ground"];d.ConstantSpeedMotor(60);press=(Feature)study.CreateFeature(d);if(press==null)throw new Exception("Press motor create failed");press.Name="PressCrank60RPM";}
  var update=(ISimulationMotorFeatureData)press.GetDefinition();update.Velocity=P("omega_rad_s");update.ReverseDirection=false;if(!press.ModifyDefinition(update,model,null))throw new Exception("Press motor modify failed");
  var check=(ISimulationMotorFeatureData)press.GetDefinition();state["press_motor_velocity"]=check.Velocity;state["press_motor_reverse"]=check.ReverseDirection;if(Math.Abs(check.Velocity-P("omega_rad_s"))>1e-9||check.ReverseDirection)throw new Exception("Press motor readback failure");
  string table=Path.Combine(output,"feed_velocity_rad_s.txt");
  if(servo==null){var face=Cylinder(c["upper"],0,0,.02);var d=(ISimulationMotorFeatureData)study.CreateDefinition(78);d.DirectionReference=face;d.Location=face;d.RelativeComponent=c["ground"];d.InterpolatedMotor(1,1);if(!d.LoadSplineData(table))throw new Exception("Servo spline load failed");servo=(Feature)study.CreateFeature(d);if(servo==null)throw new Exception("Servo motor create failed");servo.Name="ServoRollCam";}
  var sd=(ISimulationMotorFeatureData)servo.GetDefinition();sd.InterpolatedMotor(1,1);if(!sd.LoadSplineData(table))throw new Exception("Servo spline reload failed");sd.ReverseDirection=true;if(!servo.ModifyDefinition(sd,model,null))throw new Exception("Servo spline modify failed");
  sd=(ISimulationMotorFeatureData)servo.GetDefinition();state["servo_definition"]=new{motion_type=sd.MotionType,drive_type=sd.DriveType,scheme=sd.InterpolationScheme,reverse=sd.ReverseDirection,probe0=sd.GetInterpolatedValue(0),probe_peak=sd.GetInterpolatedValue(.5),probe_hold=sd.GetInterpolatedValue(.9)};
  if(sd.MotionType!=4||sd.DriveType!=1||sd.InterpolationScheme!=1||!sd.ReverseDirection)throw new Exception("Servo spline definition mismatch");
  if(Motors(model,study).Length!=2)throw new Exception("Exactly two intended actuator inputs required");
 }
 [STAThread] static int Main(string[] args){
  root=Path.GetFullPath(args[0]);int pid=Int32.Parse(args[1]);string mode=args.Length>2?args[2]:"read";if(!new[]{"couple","calculate","read","frames","sweep"}.Contains(mode))throw new Exception("Unknown mode");
  output=Path.GetFullPath(Path.Combine(root,"output/motion_practice/press_feed_20261029"));native=Path.Combine(output,"native");assembly=Path.Combine(native,"press_feed.sldasm");pending=Path.GetFullPath(Path.Combine(root,"output/assembly_reconstruction/native_call_pending.json"));stateFile=Path.Combine(output,"motion_"+mode+"_"+DateTime.UtcNow.ToString("yyyyMMdd_HHmmss")+"_state.json");
  parameters=(Dictionary<string,object>)json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"examples/press_feed_practice.json")))["parameters"];
  state["started_at_utc"]=DateTime.UtcNow.ToString("o");state["mode"]=mode;state["native_pid"]=pid;state["stage"]="preflight";
  var frozen=new Dictionary<string,string>();foreach(string dir in new[]{"src","tests","tools"})foreach(string f in Directory.GetFiles(Path.Combine(root,dir),"*",SearchOption.AllDirectories).Where(f=>f.EndsWith(".py")||f.EndsWith(".cs")))frozen[f]=Sha(f);foreach(string f in Directory.GetFiles(native,"*.sldprt"))frozen[f]=Sha(f);foreach(string f in new[]{Path.Combine(root,"examples/press_feed_practice.json"),Path.Combine(output,"source.jpeg"),Path.Combine(output,"feed_velocity_rad_s.txt"),Process.GetCurrentProcess().MainModule.FileName})frozen[f]=Sha(f);state["frozen_files"]=frozen;
  ISldWorks app=null;bool owned=false;FileStream mutex=null;
  try{
   if(mode=="calculate")state["geometry_preflight_sha256"]=NativeMotionGate.Require(root,output,assembly,"press_feed");
   mutex=new FileStream(Path.Combine(root,"output/.p6_cad.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);mutex.Lock(0,1);
   if(File.Exists(pending)||File.Exists(Path.Combine(root,"output/m3_bolt_probe/native_call_pending.json")))throw new Exception("Native guard active");
   var sw=Process.GetProcessesByName("SLDWORKS");if(sw.Length!=1||sw[0].Id!=pid)throw new Exception("Exact native PID required");
   foreach(string n in new[]{"star","mesh","runstudy","sldworks_fs","python","pythonw","standard","explicit","abaqus","slider_motion","shaper_motion"})if(Process.GetProcessesByName(n).Length>0)throw new Exception("Other worker/solver: "+n);
   app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application"));if(app.GetProcessID()!=pid||app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Exact idle session required");
   using(var f=new FileStream(pending,FileMode.CreateNew))using(var w=new StreamWriter(f))w.Write(json.Serialize(new{worker="press_feed_motion.cs",pid=pid,client_pid=Process.GetCurrentProcess().Id,phase=mode,run=output}));owned=true;
   state["motion_addin_load_return"]=app.LoadAddIn(@"D:\solidworks\SOLIDWORKS (2)\cmotionsw.dll");state["assembly_before_sha256"]=Sha(assembly);
   if(mode=="couple"||mode=="calculate"){string backup=Path.Combine(output,"before_"+mode+"_"+Sha(assembly)+".sldasm");if(!File.Exists(backup))File.Copy(assembly,backup,false);}
   int errors=0,warnings=0;var model=(ModelDoc2)app.OpenDoc6(assembly,2,1,"",ref errors,ref warnings);if(model==null)throw new Exception("Assembly open failed");
   var c=new Dictionary<string,Component2>();foreach(object o in (object[])((AssemblyDoc)model).GetComponents(true)){var co=(Component2)o;c[Path.GetFileNameWithoutExtension(co.GetPathName())]=co;}Initial(app,model,c);
   if(mode=="couple"){Couplings(app,model,c);state["save_return"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["save_return"])throw new Exception("Coupled save failed");}
   else{
    var manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();var study=(IMotionStudy)manager.GetMotionStudy("PressFeed_3Cycles");
    if(study==null){if(mode!="calculate")throw new Exception("Saved study missing");study=(IMotionStudy)manager.CreateMotionStudy();study.Name="PressFeed_3Cycles";study.Activate();study.StudyType=4;manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();study=(IMotionStudy)manager.GetMotionStudy("PressFeed_3Cycles");}
    study.Activate();state["study_type"]=study.StudyType;if(study.StudyType!=4||!study.IsActive)throw new Exception("Motion Analysis activation/type mismatch");
    if(mode=="calculate"){study.SetTime(0);Home(app,c);model.ClearSelection2(true);
     if(args.Contains("correct-rack-direction")){var rf=(Feature)((AssemblyDoc)model).FeatureByName("RollerStripNoSlip");var rd=(IRackPinionMateFeatureData)rf.GetDefinition();state["rack_reverse_before"]=rd.Reverse;rd.Reverse=true;state["rack_update_value"]=rd.Reverse;if(!rf.ModifyDefinition(rd,model,null))throw new Exception("Physical no-slip direction update failed");model.EditRebuild3();state["rack_reverse_after_edit"]=((IRackPinionMateFeatureData)rf.GetDefinition()).Reverse;}
     state["rack_direction_acceptance"]="preserve saved relation by default; optional correction only after measured wrong sign; native v=R*omega decides acceptance";Record();
     var general=(IMotionStudyProperties)study.GetProperties(4);state["frame_rate_set_return"]=general.SetFrameRate(100);state["result_frame_rate"]=general.GetFrameRate();var solver=(ICosmosMotionStudyProperties)study.GetProperties(4);state["solver_max_step_before_s"]=solver.MaxStepSize;solver.MaxStepSize=.001;state["solver_max_step_s"]=solver.MaxStepSize;if(general.GetFrameRate()!=100||Math.Abs(solver.MaxStepSize-.001)>1e-10)throw new Exception("Sampling/step controls did not persist");
     study.SetDuration(P("duration_s"));ConfigureMotors(model,study,c);state["stage"]="calculating";Record();state["calculate_return"]=study.Calculate();if(!(bool)state["calculate_return"])throw new Exception("Calculate failed");study.SetTime(0);state["calculated_checkpoint_save"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["calculated_checkpoint_save"])throw new Exception("Calculated checkpoint save failed");}
    state["active_motor_count"]=Motors(model,study).Length;if((int)state["active_motor_count"]!=2)throw new Exception("Actuator count mismatch");state["duration_s"]=study.GetDuration();
    var result=(ICosmosMotionStudyResults)study.GetResults(4);var plot=(MotionPlotFeatureData)result.CreatePlotFeatureData();plot.Visibility=false;var x=(MotionPlotAxisFeatureData)result.CreatePlotXAxisFeatureData();x.Type=0;
    var punch=Cylinder(c["punch"],0,0,.0031);var crank=Cylinder(c["crank"],0,0,.0061);var upper=Cylinder(c["upper"],0,0,.02);var lower=Cylinder(c["lower"],0,0,.02);var stock=StockFace(c["stock"]);
    var pm=(MassProperty)((ModelDoc2)c["punch"].GetModelDoc2()).Extension.CreateMassProperty();state["punch_local_com_m"]=Values(pm.CenterOfMass);
    var axes=new[]{Axis(result,6,1,punch),Axis(result,7,1,punch),Axis(result,8,1,punch),Axis(result,10,2,crank),Axis(result,10,2,upper),Axis(result,10,2,lower),Axis(result,6,0,stock),Axis(result,7,0,stock),Axis(result,8,0,stock)};
    string[] names={"punch_position_raw","punch_velocity_raw","punch_acceleration_raw","crank_omega_raw","upper_omega_raw","lower_omega_raw","stock_position_raw","stock_velocity_raw","stock_acceleration_raw"};
    for(int i=0;i<axes.Length;i++){state["reading_axis"]=names[i];Record();var values=(IMotionPlotFeatureOutput)result.GetValues(plot,x,new DispatchWrapper[]{new DispatchWrapper(axes[i])});if(values==null)throw new Exception("Native GetValues returned null: "+names[i]);var times=Values(values.GetXAxis());if(i==0)state["time_s"]=times;else if(!times.SequenceEqual((double[])state["time_s"]))throw new Exception("Axis time grids differ");int k=i;Read(names[i],()=>values.GetYAxis(axes[k]));var f=Plot(model,result,plot,x,axes[i],names[i]);if(f==null)throw new Exception("Plot create failed");string path=Path.Combine(output,Path.GetFileNameWithoutExtension(stateFile)+"_"+names[i]+".csv");state[names[i]+"_csv"]=path;if(!result.ExportCSVFile(f,path))throw new Exception("CSV export failed");}
    state["stage"]="native_arrays_read";Record();if(mode=="sweep")SweepPress(app,model,c);study.SetTime(0);model.ClearSelection2(true);
    if(mode=="frames"){var palette=new Dictionary<string,double[]>{{"ground",new[]{.6,.65,.7}},{"crank",new[]{.95,.4,.15}},{"rod",new[]{.95,.7,.15}},{"punch",new[]{.85,.2,.25}},{"upper",new[]{.1,.5,.85}},{"lower",new[]{.1,.5,.85}},{"stock",new[]{.15,.7,.4}}};foreach(var pair in palette){var rgb=pair.Value;c[pair.Key].MaterialPropertyValues=new[]{rgb[0],rgb[1],rgb[2],.3,.7,.3,.2,pair.Key=="ground"?.5:0,0};}state["component_colour_overrides"]="assembly display only; native part files remain frozen";}
    if(mode=="frames"&&args.Length>3&&args[3]=="toggle-view-key-playback")state["disable_view_key_playback_return"]=app.RunCommand(2643,"");
    model.ShowNamedView2("*Front",1);model.ViewZoomtofit2();model.GraphicsRedraw2();
    if(mode=="calculate"||mode=="frames"){state["save_return"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["save_return"])throw new Exception("Study save failed");}
    if(mode=="frames"){string frames=Path.Combine(output,"native_frames_camera");Directory.CreateDirectory(frames);study.Stop();var avi=(IAVIParameter)manager.CreateAVIParameter();avi.OutputType=4;avi.RendererType=0;avi.MotionBlur=false;avi.SaveEntireAnimation=false;avi.StartTime=0;avi.EndTime=P("duration_s");avi.FramePerSecond=25;
     state["avi_parameter_readback"]=new{fps=avi.FramePerSecond,start=avi.StartTime,end=avi.EndTime,entire=avi.SaveEntireAnimation,type=avi.OutputType};Record();if(Math.Abs(avi.FramePerSecond-25)>1e-9||Math.Abs(avi.StartTime)>1e-9||Math.Abs(avi.EndTime-3)>1e-9||avi.SaveEntireAnimation||avi.OutputType!=4)throw new Exception("AVI parameter range/rate readback mismatch");
     state["stage"]="exporting_native_frames";Record();state["frames_export_return"]=study.SaveToAVI(Path.Combine(frames,"frame.png"),(AVIParameter)avi);if(!(bool)state["frames_export_return"])throw new Exception("Native frames failed");
     var exportWait=Stopwatch.StartNew();int count=0;while(exportWait.Elapsed.TotalSeconds<60){count=Directory.GetFiles(frames,"frame-*.png").Length;state["native_exported_frame_count"]=count;if(count>=76)break;Record();System.Threading.Thread.Sleep(500);}state["export_files_wait_s"]=exportWait.Elapsed.TotalSeconds;if(count!=76)throw new Exception("Native export frame count must be 76; got "+count);}
   }
   CloseOwn(app);if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Documents remain");foreach(var pair in frozen)if(Sha(pair.Key)!=pair.Value)throw new Exception("Frozen input changed: "+pair.Key);
   state["assembly_sha256"]=Sha(assembly);if((mode=="read"||mode=="sweep")&&(string)state["assembly_before_sha256"]!=Sha(assembly))throw new Exception("Read-only assembly hash changed");
   state["stage"]="completed_"+mode;state["finished_at_utc"]=DateTime.UtcNow.ToString("o");File.Move(pending,Path.Combine(output,"motion_completed_"+DateTime.UtcNow.Ticks+".json"));owned=false;state["guard_retained"]=false;Record();Console.WriteLine(state["stage"]+" "+stateFile);return 0;
  }catch(Exception ex){state["stage"]="needs_review";state["error"]=ex.ToString();try{if(owned&&app!=null){CloseOwn(app);if(app.GetDocuments()==null&&app.ActiveDoc==null){File.Move(pending,Path.Combine(output,"motion_failed_returned_closed_"+DateTime.UtcNow.Ticks+".json"));owned=false;}}}catch(Exception cleanup){state["cleanup_error"]=cleanup.ToString();}state["guard_retained"]=owned;Record();Console.WriteLine(ex);return 1;}
  finally{if(mutex!=null){try{mutex.Unlock(0,1);}catch{}mutex.Dispose();}}
 }
}

