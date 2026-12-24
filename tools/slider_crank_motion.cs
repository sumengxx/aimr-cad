// Strongly typed, serialized Motion Analysis result diagnostic and export.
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

class SliderMotion {
  static string root,output,native,assembly,pending,stateFile;
 static JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16000000};
 static Dictionary<string,object> state=new Dictionary<string,object>();
 static string Sha(string p){using(var h=SHA256.Create())using(var f=File.OpenRead(p))return BitConverter.ToString(h.ComputeHash(f)).Replace("-","").ToLowerInvariant();}
  static void Record(){File.WriteAllText(stateFile,json.Serialize(state),new UTF8Encoding(false));}
  static double[] Values(object raw){var a=raw as Array;if(a==null||a.Rank!=1)throw new InvalidOperationException("Expected a one-dimensional result array");var d=new double[a.Length];for(int i=0;i<d.Length;i++)d[i]=Convert.ToDouble(a.GetValue(i+a.GetLowerBound(0)));return d;}
  static double[] ReadArray(string name,Func<object> getter){
   try{object raw=getter();var a=raw as Array;state[name+"_descriptor"]=new{is_null=raw==null,type=raw==null?null:raw.GetType().FullName,rank=a==null?0:a.Rank,length=a==null?0:a.Length};Record();if(raw==null)return null;var values=Values(raw);state[name]=values;Record();return values;}
   catch(Exception ex){state[name+"_error"]=ex.ToString();Record();return null;}
  }
 static object Cylinder(Component2 c,double x,double radius){
  var part=(PartDoc)c.GetModelDoc2();
  foreach(object b in (object[])part.GetBodies2(0,false))foreach(object f in (object[])((Body2)b).GetFaces()){
   var face=(Face2)f;var s=(Surface)face.GetSurface();if(!s.IsCylinder())continue;
   var p=Values(s.CylinderParams);if(Math.Abs(p[0]-x)<1e-7&&Math.Abs(p[1])<1e-7&&Math.Abs(p[6]-radius)<1e-7)return c.GetCorresponding(f);
  }throw new Exception("Cylinder reference missing");
 }
 static void CloseOwned(ISldWorks app){
  var docs=app.GetDocuments() as object[];if(docs==null)return;
  var rows=new List<Tuple<string,string,int>>();foreach(object o in docs){var d=(ModelDoc2)o;rows.Add(Tuple.Create(d.GetPathName(),d.GetTitle(),d.GetType()));}
  foreach(var r in rows.OrderBy(x=>x.Item3==2?0:1))if(!String.IsNullOrEmpty(r.Item1)&&Path.GetFullPath(r.Item1).StartsWith(native+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)&&app.GetOpenDocumentByName(r.Item1)!=null)app.CloseDoc(r.Item2);
 }
 static MotionPlotAxisFeatureData Axis(ICosmosMotionStudyResults result,int type,int component,object entity){
   var a=(MotionPlotAxisFeatureData)result.CreatePlotYAxisFeatureData();a.Type=type;a.Component=component;a.Entities=new Entity[]{(Entity)entity};return a;
 }
  static Feature Plot(ICosmosMotionStudyResults result,MotionPlotFeatureData plot,MotionPlotAxisFeatureData x,MotionPlotAxisFeatureData y,string name){
   var existing=result.GetPlotFeatures() as object[];if(existing!=null)foreach(object o in existing){var f=(Feature)o;if(f.Name==name)return f;}
   var created=(Feature)result.InsertPlotFeature(plot,x,y);if(created!=null)created.Name=name;return created;
  }
  static object Health(ModelDoc2 model){
   var rows=new List<object>();var seen=new HashSet<string>();int errors=0,mates=0;
   Action<Feature> visit=null;visit=f=>{if(f==null||!seen.Add(f.GetID()+":"+f.Name))return;bool warning=false;int code=f.GetErrorCode2(out warning);string type=f.GetTypeName2();rows.Add(new{id=f.GetID(),name=f.Name,type=type,error_code=code,is_warning=warning});if(code!=0&&!warning)errors++;if(type.StartsWith("Mate")&&type!="MateGroup")mates++;for(var c=(Feature)f.GetFirstSubFeature();c!=null;c=(Feature)c.GetNextSubFeature())visit(c);};
   for(var f=(Feature)model.FirstFeature();f!=null;f=(Feature)f.GetNextFeature())visit(f);
   if(errors!=0)throw new Exception("Native feature errors present");return new{healthy=true,mate_count=mates,features=rows};
  }
  static Tuple<int,double> Collision(ModelDoc2 model){
   var manager=(IInterferenceDetectionMgr)((AssemblyDoc)model).InterferenceDetectionManager;
   try{manager.TreatCoincidenceAsInterference=false;manager.IgnoreHiddenBodies=false;manager.IncludeMultibodyPartInterferences=true;var collisions=manager.GetInterferences() as object[];int count=collisions==null?0:collisions.Length;double volume=0;foreach(object raw in collisions??new object[0])volume+=((IInterference)raw).Volume*1e9;if(manager.GetInterferenceCount()!=count)throw new Exception("Incomplete interference records");return Tuple.Create(count,volume);}finally{manager.Done();}
  }
 static void Pose(ISldWorks app,Component2 component,double angle,double x,double y,double z){
  double co=Math.Cos(angle),si=Math.Sin(angle);
  component.Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(new double[]{co,si,0,-si,co,0,0,0,1,x,y,z,1,0,0,0});
 }
 static double[] World(ISldWorks app,Component2 component,double x,double y,double z){
  var p=(MathPoint)((MathUtility)app.GetMathUtility()).CreatePoint(new double[]{x,y,z});
  return Values(((MathPoint)p.MultiplyTransform(component.Transform2)).ArrayData);
 }
 static void InitialCheck(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> cs){
  var o=World(app,cs["crank"],0,0,0);var b=World(app,cs["crank"],.025,0,0);var br=World(app,cs["rod"],0,0,0);var c=World(app,cs["rod"],.1,0,0);var s=World(app,cs["slider"],0,0,0);
  double e=new[]{Math.Abs(b[0]-br[0]),Math.Abs(b[1]-br[1]),Math.Abs(c[0]-s[0]),Math.Abs(c[1]-s[1]),Math.Abs(s[1]),Math.Abs(o[0]),Math.Abs(o[1]),Math.Abs(br[2]-.016),Math.Abs(s[2])}.Max()*1000;
  double angle=Math.Atan2(b[1]-o[1],b[0]-o[0])*180/Math.PI;
  state["initial_points_m"]=new{o=o,b=b,br=br,c=c,s=s};state["initial_closure_mm"]=e;state["initial_angle_deg"]=angle;
  if(e>.02||Math.Abs(angle-45)>.01||c[0]<=b[0]||!cs["base"].IsFixed()||cs["slider"].IsFixed()||cs["rod"].IsFixed()||cs["crank"].IsFixed())throw new Exception("Initial pose/branch/fixed state failed");
 }
  static void Sweep(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> cs,double[] times,double[] positions,double[] angular){
   if(times.Length!=positions.Length||times.Length!=angular.Length||Math.Abs(times[0])>1e-9||Math.Abs(times.Last()-2)>1e-9)throw new Exception("Incomplete native cycle for interference sweep");
   foreach(double speed in angular)if(Math.Abs(speed-180)>.001)throw new Exception("Sweep requires verified positive constant 30 rpm");
   var rows=new List<object>();state["interference_samples"]=rows;state["interference_method"]="Native BREP interference at all 51 recorded result times; slider X from native arrays, crank angle integrated from verified constant native Z angular speed; unsaved pose changes";
   double maxClosure=0;Pose(app,cs["slider"],0,positions[0],.02,0);var control=Collision(model);state["interference_positive_control"]=new{slider_shift_y_mm=20,count=control.Item1,volume_mm3=control.Item2};Record();if(control.Item1==0||control.Item2<=0)throw new Exception("Native positive interference control failed");
   for(int i=0;i<times.Length;i++){
    double theta=Math.PI/4+angular[0]*Math.PI/180*times[i],bx=.025*Math.Cos(theta),by=.025*Math.Sin(theta),cx=positions[i];
    Pose(app,cs["crank"],theta,0,0,0);Pose(app,cs["rod"],Math.Atan2(-by,cx-bx),bx,by,.016);Pose(app,cs["slider"],0,cx,0,0);
    var b=World(app,cs["crank"],.025,0,0);var br=World(app,cs["rod"],0,0,0);var c=World(app,cs["rod"],.1,0,0);var s=World(app,cs["slider"],0,0,0);
    double closure=new[]{Math.Abs(b[0]-br[0]),Math.Abs(b[1]-br[1]),Math.Abs(c[0]-s[0]),Math.Abs(c[1]-s[1]),Math.Abs(s[0]-cx),Math.Abs(s[1])}.Max()*1000;maxClosure=Math.Max(maxClosure,closure);if(closure>.02){state["failed_sweep_pose"]=new{time_s=times[i],intended_x=cx,b=b,br=br,c=c,s=s,closure_mm=closure};Record();throw new Exception("Sweep pose did not follow native samples");}
    var collision=Collision(model);int count=collision.Item1;double volume=collision.Item2;
    rows.Add(new{time_s=times[i],angle_deg=theta*180/Math.PI,closure_mm=closure,count=count,volume_mm3=volume});if(i%10==0)Record();if(count!=0)throw new Exception("Native interference detected at time "+times[i]);
   }
   double initial=Math.PI/4,ix=.025*Math.Cos(initial),iy=.025*Math.Sin(initial),sx=positions[0];Pose(app,cs["crank"],initial,0,0,0);Pose(app,cs["rod"],Math.Atan2(-iy,sx-ix),ix,iy,.016);Pose(app,cs["slider"],0,sx,0,0);model.EditRebuild3();InitialCheck(app,model,cs);
   state["interference_sample_count"]=rows.Count;state["interference_max_closure_mm"]=maxClosure;state["continuous_collision_detection"]="not_performed; discrete native samples only";
  }
 [STAThread] static int Main(string[] args){
   root=Path.GetFullPath(args[0]);int pid=Int32.Parse(args[1]);output=Path.GetFullPath(Path.Combine(root,"output/motion_practice/slider_crank_20261029"));native=Path.Combine(output,"native");assembly=Path.Combine(native,"slider_crank.sldasm");pending=Path.Combine(root,"output/assembly_reconstruction/native_call_pending.json");
   string mode=args.Length>2?args[2]:"read-existing";if(mode!="read-existing"&&mode!="calculate"&&mode!="repair-speed"&&mode!="finalize"&&mode!="finalize-frames"&&mode!="inspect"&&mode!="sweep")throw new ArgumentException("Unknown mode");bool calculate=mode=="calculate"||mode=="repair-speed",finalize=mode=="finalize"||mode=="finalize-frames";
   stateFile=Path.Combine(output,"csharp_"+mode+"_"+DateTime.UtcNow.ToString("yyyyMMdd_HHmmss")+"_state.json");state["mode"]=mode;state["calculate_requested"]=calculate;
  ISldWorks app=null;bool owned=false;FileStream mutex=null;
  state["started_at_utc"]=DateTime.UtcNow.ToString("o");state["native_pid"]=pid;state["stage"]="preflight";
  var frozen=new Dictionary<string,string>();
  foreach(string dir in new[]{"src","tests","tools"})foreach(string p in Directory.GetFiles(Path.Combine(root,dir),"*",SearchOption.AllDirectories).Where(p=>p.EndsWith(".py")||p.EndsWith(".cs")))frozen[p]=Sha(p);
  foreach(string p in Directory.GetFiles(native,"*.sldprt"))frozen[p]=Sha(p);
  frozen[Path.Combine(root,"examples/slider_crank_practice.json")]=Sha(Path.Combine(root,"examples/slider_crank_practice.json"));
  frozen[Process.GetCurrentProcess().MainModule.FileName]=Sha(Process.GetCurrentProcess().MainModule.FileName);
  state["frozen_files"]=frozen;
  try{
   if(calculate)state["geometry_preflight_sha256"]=NativeMotionGate.Require(root,output,assembly,"slider_crank");
   mutex=new FileStream(Path.Combine(root,"output/.p6_cad.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);mutex.Lock(0,1);
   if(File.Exists(pending)||File.Exists(Path.Combine(root,"output/m3_bolt_probe/native_call_pending.json")))throw new Exception("Native guard active");
   var sw=Process.GetProcessesByName("SLDWORKS");if(sw.Length!=1||sw[0].Id!=pid)throw new Exception("Exact native PID required");
   foreach(string name in new[]{"star","mesh","runstudy","sldworks_fs","python","pythonw","standard","explicit","abaqus"})if(Process.GetProcessesByName(name).Length>0)throw new Exception("Other worker or solver active: "+name);
   app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application"));
   if(app.GetProcessID()!=pid)throw new Exception("COM instance PID mismatch");
   if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Idle session required");
   using(var f=new FileStream(pending,FileMode.CreateNew))using(var wr=new StreamWriter(f))wr.Write(json.Serialize(new{worker="slider_crank_motion.cs",phase="early_bound_and_cosmos_results",pid=pid,client_pid=Process.GetCurrentProcess().Id,run=output}));owned=true;
   state["motion_addin_load_return"]=app.LoadAddIn(@"D:\solidworks\SOLIDWORKS (2)\cmotionsw.dll");
   int errors=0,warnings=0;
   string backup=Path.Combine(output,"working_before_phase_reset.sldasm");
   if(!File.Exists(backup))File.Copy(assembly,backup,false);
   state["working_before_sha256"]=Sha(assembly);state["preserved_before_phase_reset_sha256"]=Sha(backup);
    if(mode=="repair-speed"){string speedBackup=Path.Combine(output,"before_speed_repair_"+(string)state["working_before_sha256"]+".sldasm");if(!File.Exists(speedBackup))File.Copy(assembly,speedBackup,false);state["before_speed_repair_backup"]=speedBackup;}
   ModelDoc2 model=(ModelDoc2)app.OpenDoc6(assembly,2,1,"",ref errors,ref warnings);if(model==null)throw new Exception("Assembly open failed");
   var cs=new Dictionary<string,Component2>();foreach(object o in (object[])((AssemblyDoc)model).GetComponents(true)){var c=(Component2)o;cs[Path.GetFileNameWithoutExtension(c.GetPathName())]=c;}
    state["assembly_health"]=Health(model);var partHealth=new Dictionary<string,object>();foreach(var c in cs)partHealth[c.Key]=Health((ModelDoc2)c.Value.GetModelDoc2());state["part_health"]=partHealth;
    if(calculate){double initial=Math.PI/4,bx=.025*Math.Cos(initial),by=.025*Math.Sin(initial),cx=bx+Math.Sqrt(.01-by*by);
     Pose(app,cs["base"],0,0,0,0);Pose(app,cs["crank"],initial,0,0,0);Pose(app,cs["rod"],Math.Atan2(-by,cx-bx),bx,by,.016);Pose(app,cs["slider"],0,cx,0,0);model.EditRebuild3();}
   InitialCheck(app,model,cs);
   IMotionStudyManager manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();
   IMotionStudy study=(IMotionStudy)manager.GetMotionStudy("SliderCrank_30RPM");bool fresh=study==null;
    if(fresh&&!calculate)throw new Exception("Saved study missing; read mode cannot create it");
    if(fresh){study=(IMotionStudy)manager.CreateMotionStudy();study.Name="SliderCrank_30RPM";}study.Activate();
   int mask;state["supported_return"]=study.GetSupportedStudyTypes(out mask);state["supported_mask"]=mask;
   if((mask&4)==0)throw new Exception("Motion Analysis unsupported");
    if(calculate)study.StudyType=4;manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();study=(IMotionStudy)manager.GetMotionStudy("SliderCrank_30RPM");study.Activate();
    var motors=new List<object>();var motionFeatures=study.GetMotionFeatures() as object[];
    if(motionFeatures!=null)foreach(object obj in motionFeatures){var feature=(Feature)obj;var data=feature.GetDefinition() as ISimulationMotorFeatureData;if(data!=null)motors.Add(new{name=feature.Name,type=feature.GetTypeName2(),suppressed=feature.IsSuppressed(),velocity=data.Velocity,magnitude=data.Magnitude,motor_type=data.MotorType,motion_type=data.MotionType,drive_type=data.DriveType,reverse_direction=data.ReverseDirection,relative_component=data.RelativeComponent==null?null:data.RelativeComponent.Name2});}
    state["motor_definitions"]=motors;Record();
    if(mode=="inspect"){state["stage"]="motor_inspected";goto CloseSession;}
    if(mode=="repair-speed"){
     state["motor_edit_time_before_reset_s"]=study.GetTime();if(!study.SetTime(0)||Math.Abs(study.GetTime())>1e-9)throw new Exception("Motor edit time must be zero");state["motor_edit_time_s"]=study.GetTime();
     var active=motionFeatures.Cast<object>().Select(o=>(Feature)o).Where(f=>f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed()).OrderBy(f=>f.Name).ToArray();
     if(active.Length<1||active.Length>2)throw new Exception("Unexpected active rotary motor count");
     var deleted=new List<string>();foreach(var duplicate in active.Skip(1)){string name=duplicate.Name;model.ClearSelection2(true);if(!duplicate.Select2(false,0)||!model.Extension.DeleteSelection2(0))throw new Exception("Duplicate motor deletion failed");deleted.Add(name);}model.ClearSelection2(true);
     var kept=active[0];var data=(ISimulationMotorFeatureData)kept.GetDefinition();state["retained_motor_name"]=kept.Name;state["deleted_duplicate_motors"]=deleted;state["motor_velocity_before_repair"]=data.Velocity;
     // Local result evidence: a stored Velocity of 30 generated 30 rad/s.
     // Use the speed property, preserving the documented RPM ConstantSpeedMotor API.
     data.Velocity=Math.PI;state["motor_modify_return"]=kept.ModifyDefinition(data,model,null);if(!(bool)state["motor_modify_return"])throw new Exception("Motor velocity modify failed");
     var readback=(ISimulationMotorFeatureData)kept.GetDefinition();state["motor_velocity_after_repair"]=readback.Velocity;
     int count=((object[])study.GetMotionFeatures()).Select(o=>(Feature)o).Count(f=>f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed());state["active_rotary_motor_count"]=count;Record();
     if(count!=1||Math.Abs(readback.Velocity-Math.PI)>1e-10)throw new Exception("Single motor speed readback failed");
    }
   state["study_type_before_calculate"]=study.StudyType;
   if(study.StudyType!=4)throw new Exception("Motion Analysis type did not persist after add-in load");
    if(calculate&&(fresh||study.GetMotionFeaturesCount()==0)){
    var reference=Cylinder(cs["crank"],0,.0051);((Entity)reference).Select4(false,null);
    ISimulationMotorFeatureData data=(ISimulationMotorFeatureData)study.CreateDefinition(78);
     if(!study.SetTime(0))throw new Exception("New motor must be defined at time zero");
     data.DirectionReference=reference;data.Location=reference;data.RelativeComponent=cs["base"];data.ConstantSpeedMotor(30);data.Velocity=Math.PI;
    Feature motor=(Feature)study.CreateFeature(data);if(motor==null)throw new Exception("Motor create failed");state["motor_name"]=motor.Name;model.ClearSelection2(true);
   }
    if(calculate){study.SetDuration(2);state["calculate_return"]=study.Calculate();if(!(bool)state["calculate_return"])throw new Exception("Calculate returned false");}
    state["stage"]=calculate?"calculated":"saved_study_opened";state["study_type"]=study.StudyType;state["study_name"]=study.Name;state["duration_s"]=study.GetDuration();Record();
   if(study.StudyType!=4)throw new Exception("Study type changed during calculation");
    if(calculate){state["save_return"]=model.Save3(1,ref errors,ref warnings);Record();}
   object raw=study.GetResults(4);state["raw_result_type"]=raw.GetType().FullName;
   state["early_bound_generic"]="not_repeated_see_csharp_attempt1_serverfault";
   var cosmos=(ICosmosMotionStudyResults)raw;
   state["cosmos_plot_count_before"]=cosmos.GetPlotCount();
   var plot=(MotionPlotFeatureData)cosmos.CreatePlotFeatureData();plot.Visibility=false;
   var x=(MotionPlotAxisFeatureData)cosmos.CreatePlotXAxisFeatureData();x.Type=0;
   object sliderFace=Cylinder(cs["slider"],0,.0031);object crankFace=Cylinder(cs["crank"],0,.0051);
    var yp=Axis(cosmos,6,0,sliderFace);var yv=Axis(cosmos,7,0,sliderFace);var yw=Axis(cosmos,10,2,crankFace);
    state["result_definition"]="slider face TRANS_DISP X (observed absolute global X) and signed X velocity; crank signed Z angular velocity";
    state["axis_types"]=new[]{6,7,10};state["axis_components"]=new[]{0,0,2};state["y_axis_array_marshalling"]="DispatchWrapper[] per official C# example";Record();
    var values=(IMotionPlotFeatureOutput)cosmos.GetValues(plot,x,new DispatchWrapper[]{new DispatchWrapper(yp),new DispatchWrapper(yv)});
    if(values==null)throw new Exception("GetValues returned null");
    var times=ReadArray("time_s",()=>values.GetXAxis());var positions=ReadArray("slider_displacement_raw",()=>values.GetYAxis(yp));var velocities=ReadArray("slider_velocity_raw",()=>values.GetYAxis(yv));
    if(times==null||positions==null||velocities==null)throw new Exception("Primary result arrays missing; see individual descriptors");
    var angular=(IMotionPlotFeatureOutput)cosmos.GetValues(plot,x,new DispatchWrapper[]{new DispatchWrapper(yw)});
    var angularTimes=ReadArray("angular_time_s",()=>angular.GetXAxis());var angularVelocity=ReadArray("crank_angular_velocity_raw",()=>angular.GetYAxis(yw));
    if(angularTimes==null||angularVelocity==null)throw new Exception("Angular result arrays missing");
   state["document_units"]=model.GetUnits();state["stage"]="cosmos_values_read";Record();
    string prefix=Path.Combine(output,Path.GetFileNameWithoutExtension(stateFile));
    var pf=Plot(cosmos,plot,x,yp,"Slider_X_Position");if(pf!=null){state["position_csv_path"]=prefix+"_position.csv";state["position_csv_export"]=cosmos.ExportCSVFile(pf,(string)state["position_csv_path"]);}
    var vf=Plot(cosmos,plot,x,yv,"Slider_X_Velocity");if(vf!=null){state["velocity_csv_path"]=prefix+"_velocity.csv";state["velocity_csv_export"]=cosmos.ExportCSVFile(vf,(string)state["velocity_csv_path"]);}
    var wf=Plot(cosmos,plot,x,yw,"Crank_Z_AngularVelocity");if(wf!=null){state["angular_csv_path"]=prefix+"_angular_velocity.csv";state["angular_csv_export"]=cosmos.ExportCSVFile(wf,(string)state["angular_csv_path"]);}
    if(mode=="sweep"){Sweep(app,model,cs,times,positions,angularVelocity);state["assembly_health_after_sweep"]=Health(model);}
   study.SetTime(0);model.ShowNamedView2("*Isometric",7);model.ViewZoomtofit2();model.GraphicsRedraw2();
    if(finalize){state["save_return"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["save_return"])throw new Exception("Final save failed");state["stage"]="exporting_native_avi";Record();
   var avi=(IAVIParameter)manager.CreateAVIParameter();avi.FramePerSecond=25;avi.SaveEntireAnimation=true;avi.OutputType=1;avi.RendererType=0;avi.MotionBlur=false;avi.ScreenRatio=false;avi.PreserveRatio=false;avi.ScreenWidth=900;avi.ScreenHeight=650;
    string animationPath=Path.Combine(output,"slider_crank_motion.avi");if(mode=="finalize-frames"){string frames=Path.Combine(output,"native_frames");Directory.CreateDirectory(frames);animationPath=Path.Combine(frames,"frame.png");avi.OutputType=4;}study.Stop();
    state["animation_parameters"]=new{output_type=avi.OutputType,width=avi.ScreenWidth,height=avi.ScreenHeight,image_size=avi.ImageSize,fps=avi.FramePerSecond,save_entire=avi.SaveEntireAnimation,start=avi.StartTime,end=avi.EndTime,visible=app.Visible};state["animation_path"]=animationPath;Record();
    state["animation_export_return"]=study.SaveToAVI(animationPath,(AVIParameter)avi);if(!(bool)state["animation_export_return"])throw new Exception("Native animation export failed");}
    state["stage"]=finalize?"native_motion_exported":"native_arrays_exported";
    CloseSession:
    state["finished_at_utc"]=DateTime.UtcNow.ToString("o");
   CloseOwned(app);if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Owned documents remain");
   foreach(var row in frozen)if(Sha(row.Key)!=row.Value)throw new Exception("Frozen source/input changed: "+row.Key);
    state["assembly_sha256"]=Sha(assembly);state["open_documents"]=new string[0];if(!calculate&&!finalize&&Sha(assembly)!=(string)state["working_before_sha256"])throw new Exception("Read-only assembly hash changed");
    File.Move(pending,Path.Combine(output,"csharp_motion_completed_"+DateTime.UtcNow.Ticks+".json"));owned=false;state["guard_retained"]=false;Record();Console.WriteLine("Native Motion Analysis completed: "+mode+"; state="+stateFile);return 0;
  }catch(Exception ex){
   state["stage"]="needs_review";state["error"]=ex.ToString();state["hresult"]=ex.HResult;
   try{if(owned&&app!=null){CloseOwned(app);if(app.GetDocuments()==null&&app.ActiveDoc==null){File.Move(pending,Path.Combine(output,"csharp_motion_failed_returned_closed_"+DateTime.UtcNow.Ticks+".json"));owned=false;}}}catch(Exception cleanup){state["cleanup_error"]=cleanup.ToString();}
   state["guard_retained"]=owned;Record();Console.WriteLine(ex);return 1;
  }finally{if(mutex!=null){try{mutex.Unlock(0,1);}catch{}mutex.Dispose();}}
 }
}
