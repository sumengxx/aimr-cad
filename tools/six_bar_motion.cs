// Six-bar handle driven press. Fixed origin H and E measurement contracts.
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

class SixBarMotion {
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


 static void Initial(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> c){
  double H=P("handle_extension_m"),b=P("b_m"),a=P("a_m"),k=P("k_m"),L=P("rod_m");
  var lp=World(app,c["left"],a,0);var hp=World(app,c["handle"],H,0);var hc=World(app,c["handle"],H+b,0);var rc=World(app,c["right"],P("c_m"),0);
  var hq=World(app,c["handle"],H+k,0);var rq=World(app,c["rod"],0,0);var re=World(app,c["rod"],L,0);var ram=World(app,c["ram"],0,0);var origin=World(app,c["handle"],0,0);
  double err=new[]{Math.Abs(lp[0]-hp[0]),Math.Abs(lp[1]-hp[1]),Math.Abs(hc[0]-rc[0]),Math.Abs(hc[1]-rc[1]),Math.Abs(hq[0]-rq[0]),Math.Abs(hq[1]-rq[1]),Math.Abs(re[0]-ram[0]),Math.Abs(re[1]-ram[1]),Math.Abs(ram[0]-P("slider_x_m"))}.Max()*1000;
  state["initial_closure_mm"]=err;state["initial_points_m"]=new{P=lp,C=hc,Q=hq,E=ram,H=origin};state["assembly_health"]=Health(model);
  if(err>.02||!c["ground"].IsFixed()||c.Any(z=>z.Key!="ground"&&z.Value.IsFixed()))throw new Exception("Six-bar closure/fixed-state mismatch");
 }
  static void PartHealth(Dictionary<string,Component2> components){
   if(components.Count!=6)throw new Exception("Expected six native components");
   var rows=new List<object>();
   foreach(var pair in components){var doc=(ModelDoc2)pair.Value.GetModelDoc2();var bodies=((PartDoc)doc).GetBodies2(0,false) as object[];if(bodies==null||bodies.Length!=1)throw new Exception("Expected one solid body: "+pair.Key);int check=((Body2)bodies[0]).Check2();rows.Add(new{name=pair.Key,solid_bodies=bodies.Length,body_check2=check,health=Health(doc)});if(check!=0)throw new Exception("Native body check failed: "+pair.Key+" code="+check);}
   state["native_part_health"]=rows;Record();
  }
 static void PoseAt(ISldWorks app,Dictionary<string,Component2> c,double t,double nativeY){
  double alpha=P("alpha0_rad")+.5*(P("alpha_dead_rad")-P("alpha0_rad"))*(1-Math.Cos(2*Math.PI*t/P("period_s"))),co=Math.Cos(alpha),si=Math.Sin(alpha),a=P("a_m"),b=P("b_m"),cc=P("c_m"),d=P("d_m"),k=P("k_m"),H=P("handle_extension_m");
  double mx=d-b*co,my=-b*si,h=Math.Sqrt(mx*mx+my*my),f=(a*a-cc*cc+h*h)/(2*h),hh=Math.Sqrt(a*a-f*f),px=f*mx/h-hh*my/h,py=f*my/h+hh*mx/h,cx=px+b*co,cy=py+b*si,qx=px+k*co,qy=py+k*si;
  Pose(app,c["left"],Math.Atan2(py,px),0,0);Pose(app,c["handle"],alpha,px-H*co,py-H*si);Pose(app,c["right"],Math.Atan2(cy,cx-d),d,0);Pose(app,c["rod"],Math.Atan2(nativeY-qy,P("slider_x_m")-qx),qx,qy);Pose(app,c["ram"],0,P("slider_x_m"),nativeY);
 }
 static void Sweep(ISldWorks app,ModelDoc2 model,Dictionary<string,Component2> c){
  var ts=(double[])state["time_s"];var ys=(double[])state["ram_position_raw"];var saved=c.ToDictionary(z=>z.Key,z=>Values(z.Value.Transform2.ArrayData));var rows=new List<object>();state["interference_samples"]=rows;
  try{var ram=World(app,c["ram"],0,0);Pose(app,c["ram"],0,ram[0]+.018,ram[1]);var control=Collision(model);state["interference_positive_control"]=new{shift_x_mm=18,count=control.Item1,volume_mm3=control.Item2};Record();if(control.Item1==0)throw new Exception("Interference positive control failed");
   double max=0;for(int i=0;i<ts.Length&&ts[i]<=P("period_s")/2+1e-8;i+=5){
    PoseAt(app,c,ts[i],ys[i]);var end=World(app,c["rod"],P("rod_m"),0);var slide=World(app,c["ram"],0,0);double error=Math.Max(Math.Abs(end[0]-slide[0]),Math.Abs(end[1]-slide[1]))*1000;max=Math.Max(max,error);if(error>.02)throw new Exception("Sweep closure mismatch");var hit=Collision(model);rows.Add(new{time_s=ts[i],closure_mm=error,count=hit.Item1,volume_mm3=hit.Item2});if(rows.Count%5==0)Record();if(hit.Item1!=0)throw new Exception("Unexpected native interference at "+ts[i]);
   }state["interference_sample_count"]=rows.Count;state["interference_max_closure_mm"]=max;state["continuous_collision_detection"]="not_performed;21 distinct approach poses; return retraces same one-DOF branch";
  }finally{foreach(var pair in saved)c[pair.Key].Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(pair.Value);}Initial(app,model,c);
 }
 static void Configure(ModelDoc2 model,IMotionStudy study,Dictionary<string,Component2> c){
  study.SetTime(0);if(Math.Abs(study.GetTime())>1e-9)throw new Exception("Spline edit not at time zero");
  var f=(Feature)((AssemblyDoc)model).FeatureByName("HandleSpline");
  string table=Path.Combine(output,"handle_velocity_rad_s.txt");var face=Cylinder(c["handle"],P("handle_extension_m"),0,.0031);
  if(f==null){var data=(ISimulationMotorFeatureData)study.CreateDefinition(78);data.DirectionReference=face;data.Location=face;data.RelativeComponent=c["ground"];data.InterpolatedMotor(1,1);if(!data.LoadSplineData(table))throw new Exception("Spline load failed");f=(Feature)study.CreateFeature(data);if(f==null)throw new Exception("Handle motor create failed");f.Name="HandleSpline";}
  var update=(ISimulationMotorFeatureData)f.GetDefinition();update.InterpolatedMotor(1,1);if(!update.LoadSplineData(table))throw new Exception("Spline reload failed");update.ReverseDirection=false;if(!f.ModifyDefinition(update,model,null))throw new Exception("Motor modify failed");
  var check=(ISimulationMotorFeatureData)f.GetDefinition();state["motor_readback"]=new{motion_type=check.MotionType,drive_type=check.DriveType,scheme=check.InterpolationScheme,reverse=check.ReverseDirection,omega_quarter=check.GetInterpolatedValue(.5),omega_return=check.GetInterpolatedValue(1.5)};
  if(check.MotionType!=4||check.DriveType!=1||check.InterpolationScheme!=1||check.ReverseDirection||Motors(model,study).Length!=1)throw new Exception("Single handle spline definition mismatch");
 }
 [STAThread] static int Main(string[] args){
  root=Path.GetFullPath(args[0]);int pid=Int32.Parse(args[1]);string mode=args.Length>2?args[2]:"read";if(!new[]{"calculate","read","sweep","frames","probe"}.Contains(mode))throw new Exception("Unknown mode");
  output=Path.GetFullPath(Path.Combine(root,"output/motion_practice/six_bar_press_20261030"));native=Path.Combine(output,"native");assembly=Path.Combine(native,"six_bar_press.sldasm");pending=Path.GetFullPath(Path.Combine(root,"output/assembly_reconstruction/native_call_pending.json"));stateFile=Path.Combine(output,"motion_"+mode+"_"+DateTime.UtcNow.ToString("yyyyMMdd_HHmmss")+"_state.json");
  parameters=(Dictionary<string,object>)json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"examples/six_bar_press.json")))["parameters"];
  state["started_at_utc"]=DateTime.UtcNow.ToString("o");state["mode"]=mode;state["native_pid"]=pid;state["stage"]="preflight";
  var frozen=new Dictionary<string,string>();foreach(string dir in new[]{"src","tests","tools"})foreach(string f in Directory.GetFiles(Path.Combine(root,dir),"*",SearchOption.AllDirectories).Where(f=>f.EndsWith(".py")||f.EndsWith(".cs")))frozen[f]=Sha(f);foreach(string f in Directory.GetFiles(native,"*.sldprt"))frozen[f]=Sha(f);foreach(string f in new[]{Path.Combine(root,"examples/six_bar_press.json"),Path.Combine(output,"source.jpeg"),Path.Combine(output,"handle_velocity_rad_s.txt"),Process.GetCurrentProcess().MainModule.FileName})frozen[f]=Sha(f);state["frozen_files"]=frozen;
  ISldWorks app=null;bool owned=false;FileStream mutex=null;
  try{
   if(mode=="calculate")state["geometry_preflight_sha256"]=NativeMotionGate.Require(root,output,assembly,"six_bar_press");
   mutex=new FileStream(Path.Combine(root,"output/.p6_cad.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);mutex.Lock(0,1);if(File.Exists(pending)||File.Exists(Path.Combine(root,"output/m3_bolt_probe/native_call_pending.json")))throw new Exception("Native guard active");
   var sw=Process.GetProcessesByName("SLDWORKS");if(sw.Length!=1||sw[0].Id!=pid)throw new Exception("Exact native PID required");foreach(string name in new[]{"star","mesh","runstudy","sldworks_fs","python","pythonw","standard","explicit","abaqus","press_feed_motion","slider_motion","shaper_motion"})if(Process.GetProcessesByName(name).Length>0)throw new Exception("Other worker/solver: "+name);
   app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application"));if(app.GetProcessID()!=pid||app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Exact idle native session required");
   using(var f=new FileStream(pending,FileMode.CreateNew))using(var w=new StreamWriter(f))w.Write(json.Serialize(new{worker="six_bar_motion.cs",pid=pid,client_pid=Process.GetCurrentProcess().Id,phase=mode,run=output}));owned=true;
   state["motion_addin_load_return"]=app.LoadAddIn(@"D:\solidworks\SOLIDWORKS (2)\cmotionsw.dll");state["assembly_before_sha256"]=Sha(assembly);
   if(mode=="calculate"){string backup=Path.Combine(output,"before_calculate_"+Sha(assembly)+".sldasm");if(!File.Exists(backup))File.Copy(assembly,backup,false);}
   int errors=0,warnings=0;var model=(ModelDoc2)app.OpenDoc6(assembly,2,1,"",ref errors,ref warnings);if(model==null)throw new Exception("Assembly open failed");var c=new Dictionary<string,Component2>();foreach(object o in (object[])((AssemblyDoc)model).GetComponents(true)){var co=(Component2)o;c[Path.GetFileNameWithoutExtension(co.GetPathName())]=co;}Initial(app,model,c);
   var manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();var study=(IMotionStudy)manager.GetMotionStudy("SixBar_Press_2s");
   if(study==null){if(mode!="calculate")throw new Exception("Saved study missing");study=(IMotionStudy)manager.CreateMotionStudy();study.Name="SixBar_Press_2s";study.Activate();study.StudyType=4;manager=(IMotionStudyManager)model.Extension.GetMotionStudyManager();study=(IMotionStudy)manager.GetMotionStudy("SixBar_Press_2s");}
   PartHealth(c);study.Activate();state["study_type"]=study.StudyType;if(study.StudyType!=4||!study.IsActive)throw new Exception("Motion Analysis type/activation mismatch");
   if(mode=="calculate"){var general=(IMotionStudyProperties)study.GetProperties(4);general.SetFrameRate(100);var solver=(ICosmosMotionStudyProperties)study.GetProperties(4);solver.MaxStepSize=.001;state["result_fps"]=general.GetFrameRate();state["solver_max_step_s"]=solver.MaxStepSize;if(general.GetFrameRate()!=100||Math.Abs(solver.MaxStepSize-.001)>1e-10)throw new Exception("Solver controls did not persist");
    study.SetDuration(P("period_s"));Configure(model,study,c);state["stage"]="calculating";Record();state["calculate_return"]=study.Calculate();if(!(bool)state["calculate_return"])throw new Exception("Calculate failed");study.SetTime(0);state["calculated_checkpoint_save"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["calculated_checkpoint_save"])throw new Exception("Calculated checkpoint save failed");}
   state["active_motor_count"]=Motors(model,study).Length;state["duration_s"]=study.GetDuration();if((int)state["active_motor_count"]!=1)throw new Exception("Single input required");
   var result=(ICosmosMotionStudyResults)study.GetResults(4);var plot=(MotionPlotFeatureData)result.CreatePlotFeatureData();plot.Visibility=false;var x=(MotionPlotAxisFeatureData)result.CreatePlotXAxisFeatureData();x.Type=0;
   var ram=Cylinder(c["ram"],0,0,.0031);var hand=Cylinder(c["handle"],0,0,.008);var hf=Cylinder(c["handle"],P("handle_extension_m"),0,.0031);var lf=Cylinder(c["left"],0,0,.0061);var rf=Cylinder(c["right"],0,0,.0061);
   var axes=new[]{Axis(result,6,1,ram),Axis(result,7,1,ram),Axis(result,8,1,ram),Axis(result,6,1,hand),Axis(result,7,1,hand),Axis(result,8,1,hand),Axis(result,10,2,hf),Axis(result,10,2,lf),Axis(result,10,2,rf)};
   string[] names={"ram_position_raw","ram_velocity_raw","ram_acceleration_raw","hand_position_raw","hand_velocity_raw","hand_acceleration_raw","handle_omega_raw","left_omega_raw","right_omega_raw"};
   for(int i=0;i<axes.Length;i++){state["reading_axis"]=names[i];Record();var values=(IMotionPlotFeatureOutput)result.GetValues(plot,x,new DispatchWrapper[]{new DispatchWrapper(axes[i])});if(values==null)throw new Exception("No native values: "+names[i]);var times=Values(values.GetXAxis());if(i==0)state["time_s"]=times;else if(!times.SequenceEqual((double[])state["time_s"]))throw new Exception("Axis time grids differ");int k=i;Read(names[i],()=>values.GetYAxis(axes[k]));var feature=Plot(model,result,plot,x,axes[i],names[i]);if(feature==null)throw new Exception("Plot create failed");string path=Path.Combine(output,Path.GetFileNameWithoutExtension(stateFile)+"_"+names[i]+".csv");state[names[i]+"_csv"]=path;if(!result.ExportCSVFile(feature,path))throw new Exception("CSV export failed");}
   state["stage"]="native_arrays_read";Record();if(mode=="sweep")Sweep(app,model,c);
   if(mode=="probe"){var saved=c.ToDictionary(z=>z.Key,z=>Values(z.Value.Transform2.ArrayData));var times=(double[])state["time_s"];int mid=Enumerable.Range(0,times.Length).OrderBy(i=>Math.Abs(times[i]-1)).First();PoseAt(app,c,1,((double[])state["ram_position_raw"])[mid]);var mgr=(IInterferenceDetectionMgr)((AssemblyDoc)model).InterferenceDetectionManager;try{mgr.TreatCoincidenceAsInterference=false;var hits=mgr.GetInterferences() as object[]??new object[0];state["endpoint_interferences"]=hits.Select(o=>{var hit=(IInterference)o;return new{parts=((object[])hit.Components).Select(z=>Path.GetFileNameWithoutExtension(((Component2)z).GetPathName())).ToArray(),volume_mm3=hit.Volume*1e9};}).ToArray();}finally{mgr.Done();foreach(var pair in saved)c[pair.Key].Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(pair.Value);}Initial(app,model,c);}
   study.SetTime(0);model.ClearSelection2(true);
   if(mode=="frames"&&args.Contains("toggle-view-key-playback"))state["disable_view_key_playback_return"]=app.RunCommand(2643,"");model.ShowNamedView2("*Front",1);model.ViewZoomtofit2();model.GraphicsRedraw2();
   if(mode=="calculate"||mode=="frames"){state["save_return"]=model.Save3(1,ref errors,ref warnings);if(!(bool)state["save_return"])throw new Exception("Study save failed");}
   if(mode=="frames"){string frames=Path.Combine(output,"native_frames_camera");Directory.CreateDirectory(frames);study.Stop();var avi=(IAVIParameter)manager.CreateAVIParameter();avi.OutputType=4;avi.RendererType=0;avi.MotionBlur=false;avi.SaveEntireAnimation=false;avi.StartTime=0;avi.EndTime=2;avi.FramePerSecond=25;state["avi_readback"]=new{fps=avi.FramePerSecond,start=avi.StartTime,end=avi.EndTime,entire=avi.SaveEntireAnimation};if(Math.Abs(avi.FramePerSecond-25)>1e-9||avi.StartTime!=0||avi.EndTime!=2||avi.SaveEntireAnimation)throw new Exception("Animation parameters failed");
    state["stage"]="exporting_native_frames";Record();state["frames_export_return"]=study.SaveToAVI(Path.Combine(frames,"frame.png"),(AVIParameter)avi);if(!(bool)state["frames_export_return"])throw new Exception("Native frames failed");var wait=Stopwatch.StartNew();int count=0;while(wait.Elapsed.TotalSeconds<60){count=Directory.GetFiles(frames,"frame-*.png").Length;state["native_frame_count"]=count;if(count>=51)break;Record();System.Threading.Thread.Sleep(500);}state["export_wait_s"]=wait.Elapsed.TotalSeconds;if(count!=51)throw new Exception("Expected 51 native frames; got "+count);}
   CloseOwn(app);if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("Owned documents remain");foreach(var pair in frozen)if(Sha(pair.Key)!=pair.Value)throw new Exception("Frozen source/input changed: "+pair.Key);
   state["assembly_sha256"]=Sha(assembly);if((mode=="read"||mode=="sweep"||mode=="probe")&&(string)state["assembly_before_sha256"]!=Sha(assembly))throw new Exception("Read-only assembly SHA changed");state["stage"]="completed_"+mode;state["finished_at_utc"]=DateTime.UtcNow.ToString("o");File.Move(pending,Path.Combine(output,"motion_completed_"+DateTime.UtcNow.Ticks+".json"));owned=false;state["guard_retained"]=false;Record();Console.WriteLine(state["stage"]+" "+stateFile);return 0;
  }catch(Exception ex){state["stage"]="needs_review";state["error"]=ex.ToString();try{if(owned&&app!=null){CloseOwn(app);if(app.GetDocuments()==null&&app.ActiveDoc==null){File.Move(pending,Path.Combine(output,"motion_failed_returned_closed_"+DateTime.UtcNow.Ticks+".json"));owned=false;}}}catch(Exception cleanup){state["cleanup_error"]=cleanup.ToString();}state["guard_retained"]=owned;Record();Console.WriteLine(ex);return 1;}
  finally{if(mutex!=null){try{mutex.Unlock(0,1);}catch{}mutex.Dispose();}}
 }
}
