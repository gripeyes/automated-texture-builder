#!/usr/bin/env hython
"""Validate the native MoonRay surface choices and Solaris material outputs."""
import sys,json,tempfile
from pathlib import Path
import hou
from pxr import UsdShade
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from automated_texture_builder.houdini import materials
lib=hou.node('/stage').createNode('materiallibrary')
maps={c:{'path':'/tmp/'+c+'.tx','lookup_space':'Raw'} for c in ('base_color','base_metalness','specular_roughness','normal','height','fuzz_weight','transmission_color','emission_color','opacity')}
p=Path('/tmp/atb_moonray_test_manifest.json');p.write_text(json.dumps({'texture_sets':[{'name':'sample','maps':maps}]}))
for model,(name,ver) in materials.MOONRAY_SURFACES.items():
 for mode in ('auto','triplanar'):
  materials.build_materials(lib,p,profile='moonray',moonray_surface=model,texture_mode=mode)
  b=lib.node('sample'); surface=b.node('dwa_base' if model=='base' else 'dwa_'+model)
  assert surface and surface.type().name() == f'Vop::DW_MOONRAY::{name}::{ver}'
  assert b.node('suboutput1').input(0)==surface
  assert b.node('normal_displacement').input(b.node('normal_displacement').inputNames().index('height'))
  stage=lib.stage(); mat=UsdShade.Material.Get(stage,'/materials/sample')
  assert mat and mat.GetOutput('moonray:surface').HasConnectedSource(), (model,mode, [(o.GetFullName()) for o in mat.GetOutputs()])
  assert not lib.errors(),lib.errors()
  if model == 'fabric':
   for target in ('warp_roughness', 'weft_roughness'):
    assert surface.input(surface.inputNames().index(target)) == b.node('specular_roughness_image')
  if model == 'emissive':
   assert 'base_color' in b.comment()
  print('PASS',model,mode)
print('DONE')
