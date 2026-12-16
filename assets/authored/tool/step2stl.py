import sys
from OCP.STEPControl import STEPControl_Reader
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
r=STEPControl_Reader(); assert r.ReadFile(sys.argv[1])==1; r.TransferRoots(); s=r.OneShape()
BRepMesh_IncrementalMesh(s,0.1,False,0.2,True)
b=Bnd_Box(); BRepBndLib.Add_s(s,b); print("bbox",[round(f(),2) for f in (b.CornerMin().X,b.CornerMin().Y,b.CornerMin().Z,b.CornerMax().X,b.CornerMax().Y,b.CornerMax().Z)])
w=StlAPI_Writer(); w.ASCIIMode=True; w.Write(s,sys.argv[2]); print('wrote')
