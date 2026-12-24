using System;
using System.IO;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using SolidWorks.Interop.sldworks;
using SolidWorks.Interop.cosworks;

public static class M3ConnectorInterop {
    static double[] Numbers(object value) {
        Array a=(Array)value; double[] result=new double[a.Length];
        for(int i=0;i<a.Length;i++) result[i]=Convert.ToDouble(a.GetValue(i));
        return result;
    }
    public static Dictionary<string,object> Read(string native,string expectedName,string outDir,bool readForce) {
        var result=new Dictionary<string,object>(); ISldWorks app=null; bool opened=false;
        Action<string> stage=delegate(string name) { File.AppendAllText(Path.Combine(outDir,"progress.txt"),DateTime.UtcNow.ToString("o")+" "+name+System.Environment.NewLine); };
        try {
            stage("connect"); app=(ISldWorks)Activator.CreateInstance(Type.GetTypeFromProgID("SldWorks.Application",true));
            object[] docs=app.GetDocuments() as object[];
            if(docs!=null && docs.Length>0) throw new Exception("OTHER_DOCUMENTS_OPEN");
            int error=0,warning=0;stage("open");
            IModelDoc2 model=(IModelDoc2)app.OpenDoc6(native,2,3,"",ref error,ref warning);
            if(model==null) throw new Exception("OPEN_FAILED "+error); opened=true;
            result["open_error"]=error;result["open_warning"]=warning;
            stage("simulation");
            ICwAddincallback callback=(ICwAddincallback)app.GetAddInObject("SldWorks.Simulation");
            ICosmosWorks cosmos=(ICosmosWorks)callback.CosmosWorks;
            ICWModelDoc doc=(ICWModelDoc)cosmos.ActiveDoc; ICWStudyManager mgr=(ICWStudyManager)doc.StudyManager;
            mgr.ActiveStudy=0; ICWStudy study=(ICWStudy)mgr.GetStudy(0);
            ICWLoadsAndRestraintsManager loads=(ICWLoadsAndRestraintsManager)study.LoadsAndRestraintsManager;
            var names=new List<string>(); ICWBoltConnector bolt=null;string name=null;
            stage("loads");
            for(int i=0;i<loads.Count;i++) {
                ICWLoadsAndRestraints item=(ICWLoadsAndRestraints)loads.GetLoadsAndRestraints(i,out error);
                names.Add(item.Name);if(item.Type==36) {bolt=(ICWBoltConnector)item;name=item.Name;}
            }
            result["names"]=names;result["bolt_name"]=name;result["names_equal"]=name==expectedName;
            if(bolt==null) throw new Exception("BOLT_MISSING");
            stage("bolt_properties");
            result["head_diameter"]=bolt.HeadDiameterValue;result["head_unit"]=bolt.HeadDiameterUnit;
            result["nut_diameter"]=bolt.NutDiameterValue;result["nut_unit"]=bolt.NutDiameterUnit;
            result["shank_diameter"]=bolt.BoltShankDiameterValue;result["preload"]=bolt.PreLoadForceValue;
            ICWResults res=(ICWResults)study.Results;
            stage("stress");result["stress"]=Numbers(res.GetMinMaxStress(9,0,1,null,0,out error));result["stress_error"]=error;
            stage("reaction");result["reaction"]=Numbers(res.GetReactionForcesAndMoments(1,null,0,out error));result["reaction_error"]=error;
            result["connector_forces_requested"]=readForce;
            if(readForce) {stage("connector_forces");result["connector_forces"]=Numbers(res.GetConnectorForces2(1,name,0,out error));result["connector_error"]=error;}
            result["completed"]=true;stage("completed");
        } catch(Exception ex) {result["error"]=ex.ToString();stage("error");}
        finally {
            if(opened && app!=null) {
                string folder=Path.GetDirectoryName(Path.GetFullPath(native));
                object[] docs=app.GetDocuments() as object[];
                if(docs!=null) foreach(object raw in docs) {
                    IModelDoc2 d=(IModelDoc2)raw;string path=d.GetPathName();
                    if(path.Length>0 && String.Equals(Path.GetDirectoryName(Path.GetFullPath(path)),folder,StringComparison.OrdinalIgnoreCase)) app.CloseDoc(d.GetTitle());
                }
            }
        }
        return result;
    }
}
