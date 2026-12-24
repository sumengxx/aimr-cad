// Shared pre-Calculate native BREP geometry probe; never touches Motion study APIs.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Web.Script.Serialization;
using SolidWorks.Interop.sldworks;

class NativeMotionGeometry {
 static JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16000000};
 static Dictionary<string,object> state=new Dictionary<string,object>(),plan;
 static string root,run,native,assembly,pending,statePath;
 static void Record(){File.WriteAllText(statePath,json.Serialize(state),new UTF8Encoding(false));}
 static Dictionary<string,object> Dict(object value){return (Dictionary<string,object>)value;}
 static double Number(object value){double d=Convert.ToDouble(value);if(Double.IsNaN(d)||Double.IsInfinity(d))throw new Exception("NONFINITE_PLAN_VALUE");return d;}
 static object[] Items(object value){return ((System.Collections.IEnumerable)value).Cast<object>().ToArray();}
 static double[] Values(object value){return Items(value).Select(Number).ToArray();}
 static void SetPose(ISldWorks app,Component2 c,Dictionary<string,object> pose){
  double a=Number(pose["angle_rad"]),co=Math.Cos(a),si=Math.Sin(a);var utility=(MathUtility)app.GetMathUtility();c.Transform2=(MathTransform)utility.CreateTransform(new[]{co,si,0,-si,co,0,0,0,1,Number(pose["x_m"]),Number(pose["y_m"]),Number(pose["z_m"]),1,0,0,0});
 }
 static void Apply(ISldWorks app,Dictionary<string,Component2> components,Dictionary<string,object> pose){
  var transforms=Dict(pose["transforms"]);if(!transforms.Keys.OrderBy(s=>s).SequenceEqual(components.Keys.OrderBy(s=>s)))throw new Exception("POSE_COMPONENT_SET_MISMATCH");
  foreach(var pair in transforms)if(pair.Key!=(string)plan["fixed_component"])SetPose(app,components[pair.Key],Dict(pair.Value));
 }
 static double Closure(ISldWorks app,Dictionary<string,Component2> components,Dictionary<string,object> pose,out double maxXY){
   double max=0;maxXY=0;var utility=(MathUtility)app.GetMathUtility();
   foreach(var raw in Items(pose["point_probes"])){var p=Dict(raw);var point=(MathPoint)utility.CreatePoint(Values(p["local_m"]));var xyz=Values(((MathPoint)point.MultiplyTransform(components[(string)p["component"]].Transform2)).ArrayData);var expected=Values(p["expected_xy_m"]);maxXY=Math.Max(maxXY,Math.Max(Math.Abs(xyz[0]-expected[0]),Math.Abs(xyz[1]-expected[1]))*1000);max=Math.Max(max,maxXY);if(p.ContainsKey("expected_xyz_m")){var target=Values(p["expected_xyz_m"]);if(target.Length!=3)throw new Exception("THREE_EXPECTED_COORDINATES_REQUIRED");for(int i=0;i<3;i++)max=Math.Max(max,Math.Abs(xyz[i]-target[i])*1000);}}
  return max;
 }
 static Dictionary<string,string> instanceAliases=new Dictionary<string,string>();
 static List<object> Collisions(ModelDoc2 model,out int unexpected){
  var mgr=(IInterferenceDetectionMgr)((AssemblyDoc)model).InterferenceDetectionManager;var rows=new List<object>();unexpected=0;
  try{mgr.TreatCoincidenceAsInterference=false;mgr.IgnoreHiddenBodies=false;mgr.IncludeMultibodyPartInterferences=true;var hits=mgr.GetInterferences() as object[]??new object[0];if(mgr.GetInterferenceCount()!=hits.Length)throw new Exception("INCOMPLETE_INTERFERENCE_ARRAY");
   var allowed=Items(plan["intentional_process_pairs"]).Select(o=>Items(o).Cast<string>().OrderBy(s=>s).ToArray()).ToList();
    var rules=plan.ContainsKey("intentional_interference_rules")?Items(plan["intentional_interference_rules"]).Select(Dict).ToArray():new Dictionary<string,object>[0];var seen=new HashSet<int>();
    foreach(object raw in hits){var hit=(IInterference)raw;var names=((object[])hit.Components).Select(o=>{var c=(Component2)o;return instanceAliases.ContainsKey(c.Name2)?instanceAliases[c.Name2]:Path.GetFileNameWithoutExtension(c.GetPathName()).ToLowerInvariant();}).OrderBy(s=>s).ToArray();double volume=hit.Volume*1e9;bool expected=allowed.Any(pair=>pair.SequenceEqual(names));string kind=expected?"process_envelope":"unexpected";
     for(int i=0;i<rules.Length;i++){var rule=rules[i];if(Items(rule["components"]).Cast<string>().OrderBy(s=>s).SequenceEqual(names)&&volume>=Number(rule["min_mm3"])&&volume<=Number(rule["max_mm3"])){expected=true;kind=(string)rule["kind"];seen.Add(i);}}
     if(!expected)unexpected++;rows.Add(new{components=names,volume_mm3=volume,intentional_process_envelope=expected,classification=kind});}
    for(int i=0;i<rules.Length;i++)if((bool)rules[i]["required"]&&!seen.Contains(i)){unexpected++;rows.Add(new{components=rules[i]["components"],classification="required_contact_missing"});}return rows;
  }finally{mgr.Done();}
 }
 static void CloseOwn(ISldWorks app){
  var docs=app.GetDocuments() as object[]??new object[0];var rows=docs.Select(o=>(ModelDoc2)o).Select(d=>new{path=d.GetPathName(),title=d.GetTitle(),type=d.GetType()}).ToArray();
  foreach(var row in rows.OrderBy(r=>r.type==2?0:1))if(!String.IsNullOrEmpty(row.path)&&Path.GetFullPath(row.path).StartsWith(native+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)&&app.GetOpenDocumentByName(row.path)!=null)app.CloseDoc(row.title);
 }
 [STAThread] static int Main(string[] args){
  root=Path.GetFullPath(args[0]);int pid=Int32.Parse(args[1]);string input=Path.GetFullPath(args[2]);run=Path.GetFullPath(args[3]);
  if(!run.StartsWith(Path.Combine(root,"output")+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)||Directory.Exists(run))throw new Exception("FRESH_PROJECT_OUTPUT_REQUIRED");Directory.CreateDirectory(run);statePath=Path.Combine(run,"state.json");
  plan=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(input));native=Path.GetFullPath((string)plan["native_dir"]);assembly=Path.GetFullPath((string)plan["assembly"]);pending=Path.Combine(root,"output/assembly_reconstruction/native_call_pending.json");
  string inputSha=NativeMotionGate.Sha(input);ISldWorks app=null;bool owned=false;FileStream mutex=null;
  state["stage"]="preflight";state["started_at_utc"]=DateTime.UtcNow.ToString("o");state["native_pid"]=pid;state["calculate_calls"]=0;state["motion_study_api_calls"]=0;state["plan_sha256"]=inputSha;Record();
  try{
   NativeMotionGate.CheckBindings(root,Dict(plan["bindings"]));NativeMotionGate.CheckBindings(root,Dict(plan["source_bindings"]));
    if(plan.ContainsKey("operation"))throw new Exception("GEOMETRY_PROBE_ONLY_NO_PACK_OR_SAVE_OPERATIONS");
   var poses=Items(plan["poses"]).Select(Dict).ToArray();var times=poses.Select(p=>Number(p["time_s"])).ToArray();double period=Number(plan["period_s"]);
   if(poses.Length<3||Math.Abs(times[0])>1e-9||Math.Abs(times.Last()-period)>1e-9||Enumerable.Range(1,times.Length-1).Any(i=>times[i]<=times[i-1])||Values(plan["critical_times_s"]).Any(t=>!times.Any(v=>Math.Abs(t-v)<1e-9)))throw new Exception("INCOMPLETE_CRITICAL_POSE_COVERAGE");
   mutex=new FileStream(Path.Combine(root,"output/.p6_cad.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);mutex.Lock(0,1);
   if(File.Exists(pending)||File.Exists(Path.Combine(root,"output/m3_bolt_probe/native_call_pending.json")))throw new Exception("NATIVE_GUARD_ACTIVE");
   var sw=Process.GetProcessesByName("SLDWORKS");if(sw.Length!=1||sw[0].Id!=pid)throw new Exception("EXACT_NATIVE_PID_REQUIRED");
   foreach(string name in new[]{"star","mesh","runstudy","sldworks_fs","python","pythonw","standard","explicit","abaqus","six_bar_motion_current","shaper_motion","press_feed_motion","slider_motion","native_geometry_probe"})if(Process.GetProcessesByName(name).Any(p=>p.Id!=Process.GetCurrentProcess().Id))throw new Exception("OTHER_WORKER_OR_SOLVER: "+name);
   app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application"));if(app.GetProcessID()!=pid||app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("EXACT_IDLE_NATIVE_SESSION_REQUIRED");
   using(var file=new FileStream(pending,FileMode.CreateNew))using(var writer=new StreamWriter(file))writer.Write(json.Serialize(new{worker="native_motion_geometry.cs",pid=pid,client_pid=Process.GetCurrentProcess().Id,run=run,phase="geometry_preflight"}));owned=true;
   int errors=0,warnings=0;var model=(ModelDoc2)app.OpenDoc6(assembly,2,3,"",ref errors,ref warnings);if(model==null)throw new Exception("NATIVE_OPEN_FAILED");
   var components=new Dictionary<string,Component2>();var nativeComponents=Items(((AssemblyDoc)model).GetComponents(true)).Cast<Component2>().ToArray();
   if(plan.ContainsKey("component_instances")){var aliases=Dict(plan["component_instances"]);var actual=nativeComponents.ToDictionary(c=>c.Name2,c=>c);if(!actual.Keys.OrderBy(s=>s).SequenceEqual(aliases.Values.Cast<string>().OrderBy(s=>s)))throw new Exception("EXACT_COMPONENT_INSTANCES_REQUIRED");foreach(var pair in aliases){components[pair.Key]=actual[(string)pair.Value];instanceAliases[(string)pair.Value]=pair.Key;}}
   else foreach(var c in nativeComponents)components[Path.GetFileNameWithoutExtension(c.GetPathName()).ToLowerInvariant()]=c;
   if(plan.ContainsKey("reference_components"))foreach(var pair in Dict(plan["reference_components"])){string path=(string)pair.Value;int re=0,rw=0;var part=app.OpenDoc6(path,1,3,"",ref re,ref rw);if(part==null)throw new Exception("REFERENCE_PART_OPEN_FAILED");app.ActivateDoc2(model.GetTitle(),false,ref re);var c=((AssemblyDoc)model).AddComponent4(path,"",0,0,0);if(c==null)throw new Exception("REFERENCE_COMPONENT_INSERT_FAILED");components[pair.Key]=c;instanceAliases[c.Name2]=pair.Key;}
   var expectedParts=Dict(plan["components"]);if(!components.Keys.OrderBy(s=>s).SequenceEqual(expectedParts.Keys.OrderBy(s=>s)))throw new Exception("COMPONENT_SET_MISMATCH");
   foreach(var pair in components){if(!String.Equals(Path.GetFullPath(pair.Value.GetPathName()),Path.GetFullPath((string)expectedParts[pair.Key]),StringComparison.OrdinalIgnoreCase))throw new Exception("COMPONENT_SOURCE_PATH_MISMATCH: "+pair.Key);if(pair.Value.IsFixed()!=(pair.Key==(string)plan["fixed_component"]))throw new Exception("FIXED_COMPONENT_MISMATCH");var bodies=((PartDoc)pair.Value.GetModelDoc2()).GetBodies2(0,false) as object[];if(bodies==null||bodies.Length!=1||((Body2)bodies[0]).Check2()!=0)throw new Exception("NATIVE_BODY_INVALID: "+pair.Key);}
   var saved=components.ToDictionary(p=>p.Key,p=>Values(p.Value.Transform2.ArrayData));var rows=new List<object>();state["poses"]=rows;
   try{Apply(app,components,poses[0]);var control=Dict(plan["positive_control"]);string name=(string)control["component"];var pose=Dict(Dict(poses[0]["transforms"])[name]);var shifted=new Dictionary<string,object>(pose);var shift=Values(control["shift_m"]);shifted["x_m"]=Number(pose["x_m"])+shift[0];shifted["y_m"]=Number(pose["y_m"])+shift[1];shifted["z_m"]=Number(pose["z_m"])+shift[2];SetPose(app,components[name],shifted);int bad;state["positive_control"]=Collisions(model,out bad);state["positive_control_unexpected_count"]=bad;Record();if(bad==0)throw new Exception("POSITIVE_CONTROL_FAILED");
    foreach(var p in poses){Apply(app,components,p);double xy;double error=Closure(app,components,p,out xy);var hits=Collisions(model,out bad);rows.Add(new{time_s=p["time_s"],max_xy_error_mm=xy,max_point_error_mm=error,unexpected_interferences=bad,interferences=hits});Record();if(error>Number(plan["position_tolerance_mm"])||bad!=0)throw new Exception("GEOMETRY_REJECTED_AT_TIME: "+p["time_s"]);}
   }finally{foreach(var pair in saved)components[pair.Key].Transform2=(MathTransform)((MathUtility)app.GetMathUtility()).CreateTransform(pair.Value);}
   CloseOwn(app);if(app.GetDocuments()!=null||app.ActiveDoc!=null)throw new Exception("DOCUMENTS_REMAIN");NativeMotionGate.CheckBindings(root,Dict(plan["bindings"]));NativeMotionGate.CheckBindings(root,Dict(plan["source_bindings"]));if(NativeMotionGate.Sha(input)!=inputSha)throw new Exception("PLAN_CHANGED");
   state["status"]="passed_geometry_preflight";state["case_id"]=plan["case_id"];state["assembly"]=assembly;state["assembly_sha256"]=NativeMotionGate.Sha(assembly);state["bindings"]=plan["bindings"];state["source_bindings"]=plan["source_bindings"];state["pose_count"]=poses.Length;state["planned_pose_count"]=poses.Length;state["unexpected_interferences"]=0;state["stage"]="completed_geometry_preflight";state["finished_at_utc"]=DateTime.UtcNow.ToString("o");
   File.Move(pending,Path.Combine(run,"completed_guard.json"));owned=false;state["guard_retained"]=false;Record();File.WriteAllText(Path.Combine(run,"geometry_preflight_proof.json"),json.Serialize(state),new UTF8Encoding(false));
   if(String.Equals(native,Path.Combine((string)plan["case_output"],"native"),StringComparison.OrdinalIgnoreCase))File.WriteAllText(Path.Combine((string)plan["case_output"],"geometry_preflight_proof.json"),json.Serialize(state),new UTF8Encoding(false));
   Console.WriteLine("completed_geometry_preflight "+statePath);return 0;
  }catch(Exception ex){state["stage"]="needs_review";state["error"]=ex.ToString();try{if(owned&&app!=null){CloseOwn(app);if(app.GetDocuments()==null&&app.ActiveDoc==null){File.Move(pending,Path.Combine(run,"failed_returned_closed_guard.json"));owned=false;}}}catch(Exception cleanup){state["cleanup_error"]=cleanup.ToString();}state["guard_retained"]=owned;Record();Console.WriteLine(ex);return 1;}
  finally{if(mutex!=null){try{mutex.Unlock(0,1);}catch{}mutex.Dispose();}}
 }
}
