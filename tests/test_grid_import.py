"""Synthetic tests for rectilinear maps, exact dimension checks, and lazy reads."""
import io,tempfile,unittest
from pathlib import Path
import numpy as np
from PIL import Image
import netCDF4 as nc
import h5py
from ocean.data import opened,Problem,summarize
from ocean.figures import model,png
from ocean.selection import resolve_bounds

def grid(path,nx=600,ny=400,transposed=False,wrong=False):
    xx=np.linspace(-179.5,179.5,nx);yy=np.linspace(89.5,-89.5,ny)
    values=np.arange(nx)[None,:]+10*np.arange(ny)[:,None];values=values.astype('f4')
    values[2,3]=np.nan
    with nc.Dataset(path,'w') as f:
        f.createDimension('X',nx);f.createDimension('Y',ny)
        x=f.createVariable('nav_x','f8',('X',));x.units='degrees_east';x.axis='X';x[:]=xx
        y=f.createVariable('nav_y','f8',('Y',));y.standard_name='latitude';y[:]=yy
        crs=f.createVariable('crs','i4');crs.grid_mapping_name='latitude_longitude'
        dims=('X','Y') if transposed else ('Y','X')
        if wrong:
            f.createDimension('X2',nx);dims=('Y','X2')
        z=f.createVariable('z','f4',dims,zlib=True,chunksizes=(min(80,nx),min(60,ny)) if transposed else (min(60,ny),min(80,nx)),fill_value=-9999)
        z.units='m';z.grid_mapping='crs';z[:]=np.ma.masked_invalid(values.T if transposed else values)
    return xx,yy,values

def config(**kwargs):
    return {'mode':'map','x':'nav_x','y':'nav_y','z':'z','options':{'reverse_y':False,'render_style':'cells'},**kwargs}

class GridImport(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup);self.path=Path(self.d.name)/'g.nc'

    def test_metadata_and_lazy_global_sampling(self):
        x,y,raw=grid(self.path)
        with opened(self.path) as (vs,_):
            m={n:v.meta() for n,v in vs.items()}
            self.assertEqual([m[n]['role'] for n in ('nav_x','nav_y','crs','z')],['lon','lat','crs','elevation'])
            self.assertEqual(m['z']['grid_candidates'][0]['shape'],[400,600])
            self.assertFalse(m['z']['grid_candidates'][0]['transpose'])
            calls=[];reader=vs['z'].reader
            vs['z'].reader=lambda ix:(calls.append(ix),reader(ix))[1]
            s,p=model(vs,config())
            a=s['display']['sampling'];self.assertTrue(a['decimated'])
            self.assertEqual(a['source_shape'],[400,600])
            self.assertEqual(a['regional_shape'],[400,600])
            self.assertLessEqual(a['read_points'],150000)
            self.assertEqual(len(calls),1)
            self.assertTrue(any(q.step>1 for q in calls[0]))
            self.assertEqual(p['baseline'][2],[float(x.min()),float(x.max()),float(y.min()),float(y.max())])
            self.assertEqual(s['layout']['xaxis']['range'],p['baseline'][2][:2])
            self.assertEqual(s['layout']['yaxis']['range'],p['baseline'][2][2:])
            self.assertEqual(s['layout']['xaxis']['constrain'],'domain');self.assertEqual(s['layout']['yaxis']['constrain'],'domain')
            expected=raw[calls[0]][::-1]
            np.testing.assert_allclose(p['z'],expected,equal_nan=True)
            self.assertEqual(summarize(vs['z'].take())['total'],240000)
            np.testing.assert_allclose(vs['z'].take(),raw,equal_nan=True)

    def test_region_first_full_resolution_and_transposed(self):
        x,y,raw=grid(self.path,transposed=True)
        with opened(self.path) as (vs,_):
            q=config(coordinates=[{'variable':'nav_x','min':100,'max':130},{'variable':'nav_y','min':0,'max':30}])
            q['ranges']=resolve_bounds(vs,q)
            before={k:list(v) for k,v in q['ranges'].items()}
            s,p=model(vs,q);a=s['display']['sampling']
            self.assertFalse(a['decimated']);self.assertEqual(before,q['ranges'])
            i,j,t=before['X'];k,l,u=before['Y'];expect=raw[k:l:u,i:j:t][::-1]
            np.testing.assert_allclose(p['z'],expect,equal_nan=True)
            self.assertEqual(a['regional_shape'],list(expect.shape))
            self.assertEqual(summarize(vs['z'].take(before))['total'],expect.size)
            self.assertEqual(vs['z'].meta()['grid_candidates'][0]['transpose'],True)
            with Image.open(io.BytesIO(png(p,{'dpi':300,'width':6,'height':4}))) as im:self.assertEqual(im.size,(1800,1200))

    def test_wrong_dimensions_same_size_and_track(self):
        grid(self.path,nx=10,ny=10,wrong=True)
        with opened(self.path) as (vs,_):
            self.assertEqual(vs['z'].meta()['grid_candidates'],[])
            with self.assertRaisesRegex(Problem,'实际维度'):model(vs,config())
            q=config(mode='track');q.pop('z')
            with self.assertRaisesRegex(Problem,'采样维度'):model(vs,q)

    def test_v73_unique_inferred_grid_lazy(self):
        p=Path(self.d.name)/'g.mat';nx,ny=600,400
        x=np.linspace(-179,179,nx);y=np.linspace(89,-89,ny)
        raw=(np.arange(nx)[None,:]+10*np.arange(ny)[:,None]).astype('f4')
        with h5py.File(p,'w') as f:
            for name,v in [('lon',x[:,None]),('lat',y[:,None]),('z',raw.T)]:
                o=f.create_dataset(name,data=v,compression='gzip',chunks=True);o.attrs['MATLAB_class']=np.bytes_('double')
        with opened(p) as (vs,_):
            self.assertTrue(vs['z'].meta()['grid_candidates'][0]['inferred'])
            self.assertEqual(vs['z'].dims,['lat','lon'])
            calls=[];reader=vs['z'].reader;vs['z'].reader=lambda ix:(calls.append(ix),reader(ix))[1]
            s,p=model(vs,config(x='lon',y='lat'))
            self.assertTrue(s['display']['sampling']['decimated']);self.assertEqual(len(calls),1)
            np.testing.assert_allclose(p['z'],raw[calls[0]][::-1])

    def test_manual_roles_and_generic_z(self):
        with nc.Dataset(self.path,'w') as f:
            f.createDimension('x',8);f.createDimension('y',6)
            x=f.createVariable('anonymous_a','f4',('x',));x[:]=np.arange(8)+110
            y=f.createVariable('anonymous_b','f4',('y',));y[:]=np.arange(6)+15
            f.createVariable('z','f4',('y','x'))[:]=1
        with opened(self.path) as (vs,_):
            self.assertEqual(vs['z'].meta()['role'],'')
            q=config(x='anonymous_a',y='anonymous_b')
            with self.assertRaisesRegex(Problem,'明确设置'):model(vs,q)
            q['coordinate_roles']={'x':'lon','y':'lat'}
            s,p=model(vs,q);self.assertEqual(p['z'].shape,(6,8))
            vs['anonymous_a'].attrs['units']='m'
            with self.assertRaisesRegex(Problem,'不兼容'):model(vs,q)
            vs['anonymous_a'].attrs['units']='degrees_east';vs['anonymous_b'].attrs['units']='degrees_north'
            vs['z'].attrs['units']='Pa'
            from ocean.data import grid_candidates
            grid_candidates(vs)
            self.assertTrue(vs['z'].meta()['grid_candidates']);self.assertEqual(vs['z'].meta()['role'],'')
            vs['z'].attrs['units']='m';self.assertEqual(vs['z'].meta()['role'],'elevation')
            vs['anonymous_a'].attrs['standard_name']='grid_longitude'
            with self.assertRaisesRegex(Problem,'旋转'):model(vs,q)

    def test_coast_antimeridian_no_chord(self):
        from ocean.maps import coast
        x,y,_=coast(np.array([-180.,180.]),np.array([-90.,90.]),bounds=[-180,180,-90,90])
        # Check every contiguous rendered segment, not unrelated paths.
        self.assertTrue(x)
        self.assertTrue(all(abs(a-b)<=180 for a,b in zip(x,x[1:]) if a is not None and b is not None))

    def test_group_dimension_identity(self):
        with nc.Dataset(self.path,'w') as f:
            a=f.createGroup('a');b=f.createGroup('b')
            for g in (a,b):g.createDimension('x',8);g.createDimension('y',6)
            x=a.createVariable('lon','f4',('x',));x[:]=np.arange(8);x.units='degrees_east'
            y=a.createVariable('lat','f4',('y',));y[:]=np.arange(6);y.units='degrees_north'
            b.createVariable('z','f4',('y','x'))[:]=1
        with opened(self.path) as (vs,_):
            self.assertEqual(vs['b/z'].meta()['grid_candidates'],[])
            with self.assertRaises(Problem):model(vs,config(x='a/lon',y='a/lat',z='b/z'))

if __name__=='__main__':unittest.main()
