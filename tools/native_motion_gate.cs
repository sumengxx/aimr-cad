// File-only gate shared by Motion workers. No COM and no solver access.
using System;
using System.IO;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Web.Script.Serialization;

public static class NativeMotionGate {
 public static string Sha(string path){using(var h=SHA256.Create())using(var s=File.OpenRead(path))return BitConverter.ToString(h.ComputeHash(s)).Replace("-","").ToLowerInvariant();}
 public static void CheckBindings(string root,Dictionary<string,object> bindings){
  string boundary=Path.GetFullPath(root)+Path.DirectorySeparatorChar;
  foreach(var pair in bindings){string path=Path.GetFullPath(pair.Key);if(!path.StartsWith(boundary,StringComparison.OrdinalIgnoreCase)||!File.Exists(path)||Sha(path)!=(string)pair.Value)throw new Exception("GEOMETRY_PREFLIGHT_BINDING_CHANGED: "+pair.Key);}
 }
 public static string Require(string root,string output,string assembly,string caseId){
  string path=Path.Combine(output,"geometry_preflight_proof.json");if(!File.Exists(path))throw new Exception("GEOMETRY_PREFLIGHT_REQUIRED");
  var json=new JavaScriptSerializer{MaxJsonLength=16000000};var proof=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path));
  if((string)proof["status"]!="passed_geometry_preflight"||(string)proof["case_id"]!=caseId||Convert.ToInt32(proof["pose_count"])!=Convert.ToInt32(proof["planned_pose_count"])||Convert.ToInt32(proof["positive_control_unexpected_count"])<1||Convert.ToInt32(proof["unexpected_interferences"])!=0)throw new Exception("GEOMETRY_PREFLIGHT_NOT_PASSED");
  if(!String.Equals(Path.GetFullPath((string)proof["assembly"]),Path.GetFullPath(assembly),StringComparison.OrdinalIgnoreCase)||(string)proof["assembly_sha256"]!=Sha(assembly))throw new Exception("GEOMETRY_PREFLIGHT_ASSEMBLY_CHANGED");
  CheckBindings(root,(Dictionary<string,object>)proof["bindings"]);CheckBindings(root,(Dictionary<string,object>)proof["source_bindings"]);
  if(!((Dictionary<string,object>)proof["bindings"]).ContainsKey(System.Diagnostics.Process.GetCurrentProcess().MainModule.FileName))throw new Exception("UNBOUND_MOTION_WORKER_BINARY");
  return Sha(path);
 }
}
