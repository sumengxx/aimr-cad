// Native Motion study for the source-bound six-link shaper demonstrator.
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

class ShaperMotion {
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
 static void Sweep(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> cs,double[] times,double[] positions,double[] omega){
  foreach(double value in omega)if(Math.Abs(value+360)>.01)throw new Exception("Sweep requires verified clockwise60rpm");
  var saved=cs.ToDictionary(k=>k.Key,k=>Values(k.Value.Transform2.ArrayData));var rows=new List<object>();state["interference_samples"]=rows;
  Pose(app,cs["ram"],0,positions[0],P("height_m")+.02);var positive=Collision(model);state["interference_positive_control"]=new{shift_y_mm=20,count=positive.Item1,volume_mm3=positive.Item2};Record();if(positive.Item1==0)throw new Exception("Interference positive control failed");
  double max=0;for(int i=0;i<times.Length;i++){
   double theta=P("theta0_rad")+omega[0]*Math.PI/180*times[i],bx=P("r_m")*Math.Cos(theta),by=P("d_m")+P("r_m")*Math.Sin(theta),rho=Math.Sqrt(bx*bx+by*by),beta=Math.Atan2(by,bx),px=P("lever_m")*bx/rho,py=P("lever_m")*by/rho,rx=positions[i],ry=P("height_m");
   Pose(app,cs["crank"],theta,0,P("d_m"));Pose(app,cs["lever"],beta,0,0);Pose(app,cs["block"],beta,bx,by);Pose(app,cs["rod"],Math.Atan2(ry-py,rx-px),px,py);Pose(app,cs["ram"],0,rx,ry);
   var b=World(app,cs["crank"],P("r_m"),0);var bb=World(app,cs["block"],0,0);var tip=World(app,cs["lever"],P("lever_m"),0);var rod=World(app,cs["rod"],0,0);var end=World(app,cs["rod"],P("rod_m"),0);var ram=World(app,cs["ram"],0,0);
   double e=new[]{Math.Abs(b[0]-bb[0]),Math.Abs(b[1]-bb[1]),Math.Abs(tip[0]-rod[0]),Math.Abs(tip[1]-rod[1]),Math.Abs(end[0]-ram[0]),Math.Abs(end[1]-ram[1]),Math.Abs(ram[0]-rx),Math.Abs(ram[1]-ry)}.Max()*1000;max=Math.Max(max,e);if(e>.02)throw new Exception("Sweep closure mismatch");var c=Collision(model);rows.Add(new{time_s=times[i],count=c.Item1,volume_mm3=c.Item2,closure_mm=e});if(i%5==0)Record();if(c.Item1!=0)throw new Exception("Interference at "+times[i]);
  }
  foreach(var pair in saved)cs[pair.Key].Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(pair.Value);Initial(app,model,cs);state["interference_sample_count"]=rows.Count;state["interference_max_closure_mm"]=max;state["continuous_collision_detection"]="not_performed";
 }
 static Feature[] Motors(ModelDoc2 model,IMotionStudy study){
  var raw=study.GetMotionFeatures() as object[];state["study_feature_count"]=study.GetMotionFeaturesCount();state["study_feature_array_null"]=raw==null;state["study_is_active"]=study.IsActive;
  if(raw!=null){state["motor_inventory_source"]="study";return raw.Select(o=>(Feature)o).Where(f=>f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed()).ToArray();}
  var rows=new List<Feature>();var seen=new HashSet<string>();Action<Feature> visit=null;visit=f=>{if(f==null||!seen.Add(f.GetID()+":"+f.Name))return;if(f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed())rows.Add(f);for(var child=(Feature)f.GetFirstSubFeature();child!=null;child=(Feature)child.GetNextSubFeature())visit(child);};for(var f=(Feature)model.FirstFeature();f!=null;f=(Feature)f.GetNextFeature())visit(f);state["motor_inventory_source"]="native_model_tree_fallback";Record();return rows.ToArray();
 }
 static void Initial(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> cs){
  double r=P("r_m"),L=P("lever_m"),l=P("rod_m"),d=P("d_m"),h=P("height_m"),theta=P("theta0_rad");
  var b=World(app,cs["crank"],r,0);var block=World(app,cs["block"],0,0);var tip=World(app,cs["lever"],L,0);var rod=World(app,cs["rod"],0,0);var end=World(app,cs["rod"],l,0);var ram=World(app,cs["ram"],0,0);var a=World(app,cs["lever"],0,0);var c=World(app,cs["crank"],0,0);
  double error=new[]{Math.Abs(a[0]),Math.Abs(a[1]),Math.Abs(c[0]),Math.Abs(c[1]-d),Math.Abs(b[0]-block[0]),Math.Abs(b[1]-block[1]),Math.Abs(tip[0]-rod[0]),Math.Abs(tip[1]-rod[1]),Math.Abs(end[0]-ram[0]),Math.Abs(end[1]-ram[1]),Math.Abs(ram[1]-h),Math.Abs(ram[0]),Math.Abs(b[0]-r*Math.Cos(theta)),Math.Abs(b[1]-d-r*Math.Sin(theta))}.Max()*1000;
  state["initial_points_m"]=new{A=a,C=c,B=b,Bblock=block,P=tip,Prod=rod,R=end,Rram=ram};state["initial_closure_mm"]=error;
  if(error>.02||!cs["ground"].IsFixed()||cs.Any(k=>k.Key!="ground"&&k.Value.IsFixed()))throw new Exception("Initial six-link configuration failed");state["assembly_health"]=Health(model);
 }
 [STAThread] static int Main(string[] args){
  root=Path.GetFullPath(args[0]);int pid=Int32.Parse(args[1]);string mode=args.Length>2?args[2]:"read";if(mode!="read"&&mode!="calculate"&&mode!="frames"&&mode!="sweep")throw new Exception("Unknown mode");
  output=Path.GetFullPath(Path.Combine(root,"output/motion_practice/shaper_20261029"));native=Path.Combine(output,"native");assembly=Path.Combine(native,"shaper.sldasm");pending=Path.Combine(root,"output/assembly_reconstruction/native_call_pending.json");stateFile=Path.Combine(output,"motion_"+mode+"_"+DateTime.UtcNow.ToString("yyyyMMdd_HHmmss")+"_state.json");
  parameters=(Dictionary<string,object>)json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"examples/shaper_practice.json")))["parameters"];
  state["started_at_utc"]=DateTime.UtcNow.ToString("o");state["mode"]=mode;state["native_pid"]=pid;state["stage"]="preflight";state["calculate_requested"]=mode=="calculate";
  var frozen=new Dictionary<string,string>();foreach(string dir in new[]{"src","tests","tools"})foreach(string file in Directory.GetFiles(Path.Combine(root,dir),"*",SearchOption.AllDirectories).Where(f=>f.EndsWith(".py")||f.EndsWith(".cs")))frozen[file]=Sha(file);foreach(string file in Directory.GetFiles(native,"*.sldprt"))frozen[file]=Sha(file);foreach(string file in new[]{Path.Combine(root,"examples/shaper_practice.json"),Path.Combine(output,"source.jpg"),Process.GetCurrentProcess().MainModule.FileName})frozen[file]=Sha(file);state["frozen_files"]=frozen;
  ISldWorks app=null;bool owned=false;FileStream mutex=null;
  try{
   if(mode=="calculate")state["geometry_preflight_sha256"]=NativeMotionGate.Require(root,output,assembly,"shaper");
   mutex=new FileStream(Path.Combine(root,"output/.p6_cad.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);mutex.Lock(0,1);
   if(File.Exists(pending)||File.Exists(Path.Combine(root,"output/m3_bolt_probe/native_call_pending.json")))throw new Exception("Native guard active");
   var sw=Process.GetProcessesByName("SLDWORKS");if(sw.Length!=1||sw[0].Id!=pid)throw new Exception("Exact native PID required");
   foreach(string name in new[]{"star","mesh","runstudy","sldworks_fs","python","pythonw","standard","explicit","abaqus","slider_motion"})if(Process.GetProcessesByName(name).Length>0)throw new Exception("Other worker or solver active: "+name);
   app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application"));if(app.GetProcessID()!=pid||app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Exact idle session required");
   using(var f=new FileStream(pending,FileMode.CreateNew))using(var writer=new StreamWriter(f))writer.Write(json.Serialize(new{worker="shaper_motion.cs",pid=pid,client_pid=Process.GetCurrentProcess().Id,phase=mode,run=output}));owned=true;
   state["motion_addin_load_return"]=app.LoadAddIn(@"D:\solidworks\SOLIDWORKS (2)\cmotionsw.dll");state["assembly_before_sha256"]=Sha(assembly);if(mode=="calculate"){string backup=Path.Combine(output,"before_calculate_"+(string)state["assembly_before_sha256"]+".sldasm");if(!File.Exists(backup))File.Copy(assembly,backup,false);state["before_calculate_backup"]=backup;}
   int errors=0,warnings=0;var model=(ModelDoc2)app.OpenDoc6(assembly,2,1,"",ref errors,ref warnings);if(model==null)throw new Exception("Open failed");
   var cs=new Dictionary<string,Component2>();foreach(object obj in (object[])((AssemblyDoc)model).GetComponents(true)){var c=(Component2)obj;cs[Path.GetFileNameWithoutExtension(c.GetPathName())]=c;}Initial(app,model,cs);
   var manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();var study=(IMotionStudy)manager.GetMotionStudy("Shaper_60RPM_CW");
   if(study==null){if(mode!="calculate")throw new Exception("Saved study missing");study=(IMotionStudy)manager.CreateMotionStudy();study.Name="Shaper_60RPM_CW";study.Activate();study.StudyType=4;manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();study=(IMotionStudy)manager.GetMotionStudy("Shaper_60RPM_CW");}
   state["study_activate_return"]=study.Activate();state["study_type"]=study.StudyType;state["study_name"]=study.Name;if(study.StudyType!=4||!study.IsActive)throw new Exception("Motion Analysis type or activation did not persist");
   if(mode=="calculate"){
    study.SetDuration(P("period_s"));state["initial_time_set_return"]=study.SetTime(0);state["motor_edit_time_s"]=study.GetTime();if(Math.Abs(study.GetTime())>1e-9)throw new Exception("Motor edit time is not zero");var features=study.GetMotionFeatures() as object[];var motors=(features??new object[0]).Select(o=>(Feature)o).Where(f=>f.GetTypeName2()=="AEMRotationalMotor"&&!f.IsSuppressed()).ToArray();
    if(motors.Length==0){var entity=Cylinder(cs["crank"],0,0,.0061);((Entity)entity).Select4(false,null);var data=(ISimulationMotorFeatureData)study.CreateDefinition(78);data.DirectionReference=entity;data.Location=entity;data.RelativeComponent=cs["ground"];data.ConstantSpeedMotor(P("rpm"));var motor=(Feature)study.CreateFeature(data);if(motor==null)throw new Exception("Motor create failed");state["motor_name"]=motor.Name;motors=new[]{motor};model.ClearSelection2(true);}
    else if(motors.Length!=1)throw new Exception("Multiple motors; do not calculate");
    var update=(ISimulationMotorFeatureData)motors[0].GetDefinition();state["created_motor_velocity_before_modify"]=update.Velocity;update.Velocity=Math.Abs(P("omega_rad_s"));update.ReverseDirection=P("omega_rad_s")<0;if(!motors[0].ModifyDefinition(update,model,null))throw new Exception("Initial motor velocity modify failed");var verified=(ISimulationMotorFeatureData)motors[0].GetDefinition();state["initial_motor_velocity_after_modify"]=verified.Velocity;state["initial_motor_reverse_direction"]=verified.ReverseDirection;if(Math.Abs(verified.Velocity-Math.Abs(P("omega_rad_s")))>1e-9||verified.ReverseDirection!=(P("omega_rad_s")<0))throw new Exception("Initial motor speed/direction readback mismatch");
    study.SetDuration(P("period_s"));state["stage"]="calculating";Record();state["calculate_return"]=study.Calculate();if(!(bool)state["calculate_return"])throw new Exception("Calculate failed");if(study.StudyType!=4)throw new Exception("Study type changed");
   }
   var active=Motors(model,study);state["active_motor_count"]=active.Length;if(active.Length!=1)throw new Exception("Exactly one native input required");var motorData=(ISimulationMotorFeatureData)active[0].GetDefinition();state["motor_velocity_readback"]=motorData.Velocity;state["motor_reverse_direction_readback"]=motorData.ReverseDirection;state["duration_s"]=study.GetDuration();
   var result=(ICosmosMotionStudyResults)study.GetResults(4);var plot=(MotionPlotFeatureData)result.CreatePlotFeatureData();plot.Visibility=false;var x=(MotionPlotAxisFeatureData)result.CreatePlotXAxisFeatureData();x.Type=0;
   object ramFace=Cylinder(cs["ram"],0,0,.0031),crankFace=Cylinder(cs["crank"],0,0,.0061),leverFace=Cylinder(cs["lever"],0,0,.0051);
   var axes=new[]{Axis(result,6,0,ramFace),Axis(result,7,0,ramFace),Axis(result,8,0,ramFace),Axis(result,10,2,crankFace),Axis(result,10,2,leverFace),Axis(result,11,2,leverFace)};
   var wrapped=axes.Select(a=>new DispatchWrapper(a)).ToArray();var values=(IMotionPlotFeatureOutput)result.GetValues(plot,x,wrapped);Read("time_s",()=>values.GetXAxis());
   string[] names={"ram_position_raw","ram_velocity_raw","ram_acceleration_raw","crank_omega_raw","lever_omega_raw","lever_alpha_raw"};
   for(int i=0;i<axes.Length;i++){int index=i;Read(names[i],()=>values.GetYAxis(axes[index]));var feature=Plot(model,result,plot,x,axes[i],names[i]);if(feature==null)throw new Exception("Plot insert failed");string file=Path.Combine(output,Path.GetFileNameWithoutExtension(stateFile)+"_"+names[i]+".csv");state[names[i]+"_csv"]=file;if(!result.ExportCSVFile(feature,file))throw new Exception("Native CSV export failed");}
   state["stage"]="native_arrays_read";Record();if(mode=="sweep")Sweep(app,model,cs,(double[])state["time_s"],(double[])state["ram_position_raw"],(double[])state["crank_omega_raw"]);study.SetTime(0);model.ClearSelection2(true);if(mode=="frames"&&args.Length>3&&args[3]=="toggle-view-key-playback")state["disable_view_key_playback_command_return"]=app.RunCommand(2643,"");model.ShowNamedView2("*Front",1);model.ViewZoomtofit2();model.GraphicsRedraw2();
   if(mode=="calculate"||mode=="frames"){state["save_return"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["save_return"])throw new Exception("Study save failed");}
   if(mode=="frames"){
    string frames=Path.Combine(output,"native_frames_camera");Directory.CreateDirectory(frames);var avi=(IAVIParameter)manager.CreateAVIParameter();avi.FramePerSecond=25;avi.SaveEntireAnimation=true;avi.OutputType=4;avi.RendererType=0;avi.MotionBlur=false;study.Stop();state["stage"]="exporting_native_frames";state["native_frame_directory"]=frames;Record();state["frames_export_return"]=study.SaveToAVI(Path.Combine(frames,"frame.png"),(AVIParameter)avi);if(!(bool)state["frames_export_return"])throw new Exception("Native frame export failed");
   }
   CloseOwn(app);if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Owned documents remain");foreach(var pair in frozen)if(Sha(pair.Key)!=pair.Value)throw new Exception("Frozen source/input changed: "+pair.Key);
   state["assembly_sha256"]=Sha(assembly);if((mode=="read"||mode=="sweep")&&(string)state["assembly_before_sha256"]!=Sha(assembly))throw new Exception("Read-only hash changed");
   state["open_documents"]=new string[0];state["stage"]="completed_"+mode;state["finished_at_utc"]=DateTime.UtcNow.ToString("o");File.Move(pending,Path.Combine(output,"motion_completed_"+DateTime.UtcNow.Ticks+".json"));owned=false;state["guard_retained"]=false;Record();Console.WriteLine(state["stage"]+" "+stateFile);return 0;
  }catch(Exception ex){state["stage"]="needs_review";state["error"]=ex.ToString();try{if(owned&&app!=null){CloseOwn(app);if(app.GetDocuments()==null&&app.ActiveDoc==null){File.Move(pending,Path.Combine(output,"motion_failed_returned_closed_"+DateTime.UtcNow.Ticks+".json"));owned=false;}}}catch(Exception cleanup){state["cleanup_error"]=cleanup.ToString();}state["guard_retained"]=owned;Record();Console.WriteLine(ex);return 1;}
  finally{if(mutex!=null){try{mutex.Unlock(0,1);}catch{}mutex.Dispose();}}
 }
}
