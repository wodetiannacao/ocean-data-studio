# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all,collect_data_files,copy_metadata
datas=[('ocean/static','ocean/static'),('ocean/samples','ocean/samples'),('ocean/maps','ocean/maps')]
binaries=[];hiddenimports=['webview.platforms.edgechromium','uvicorn.lifespan.on','uvicorn.protocols.http.h11_impl','matplotlib.backends.backend_agg','tzdata','xlrd','openpyxl']
for module in ('netCDF4','cftime','h5py','webview','pythonnet','clr_loader','tzdata'):
    d,b,h=collect_all(module);datas+=d;binaries+=b;hiddenimports+=h
for name in ('fastapi','starlette','uvicorn','openpyxl','xlrd','tzdata'):
    datas+=copy_metadata(name)
a=Analysis(['desktop.py'],pathex=['.'],binaries=binaries,datas=datas,hiddenimports=hiddenimports,hookspath=[],excludes=['IPython','notebook','tkinter','PyQt5','PyQt6','PySide6','playwright','pytest','xarray','plotly'])
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='OceanDataStudio',debug=False,console=False)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='OceanDataStudio')
