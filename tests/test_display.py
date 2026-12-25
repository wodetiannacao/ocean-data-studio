import io,unittest,tempfile
from pathlib import Path
import numpy as np
import netCDF4 as nc
from matplotlib.image import imread
from ocean.display import process_grid,smooth_axis,gaps,axis_scale
from ocean.colors import colorstyle,contour_values
from ocean.figures import model,png,geometry
from ocean.data import Problem,opened,summarize

class Processing(unittest.TestCase):
    def test_mean_gaussian_physical_and_barriers(self):
        a=np.array([[0,2,8,np.nan,50,60]],float)
        c=np.array([0,1,3,4,5,6],float)
        r=smooth_axis(a,c,np.zeros(5,bool),1,'mean',4)
        np.testing.assert_allclose(r,[[1,10/3,5,np.nan,55,55]],equal_nan=True)
        g=smooth_axis(a,c,np.zeros(5,bool),1,'gaussian',1)
        w=np.exp(-.5*np.array([0,1,3])**2)
        self.assertAlmostEqual(g[0,0],(w@[0,2,8])/w.sum())
        self.assertTrue(np.isnan(g[0,3]))
        self.assertTrue(g[0,2]<8 and g[0,4]>50)
        t=np.array([0.,3600,7200,360000,363600,367200])
        c,u=axis_scale(t,'',time_seconds=True)
        self.assertEqual(u,'h');np.testing.assert_array_equal(c,[0,1,2,100,101,102])
        b,cad=gaps(t);self.assertEqual(list(b),[False,False,True,False,False])
        a=np.array([[0,0,0,100,100,100]],float)
        g=smooth_axis(a,c,b,1,'gaussian',200)
        np.testing.assert_allclose(g,a)
        z=np.array([[1,2,3],[7,8,9],[13,14,15]],float)
        _,_,r,_=process_grid([0,1,2],[0,10,20],z,{'smooth':'mean','smooth_x':2,'smooth_y':0},'hours','m')
        np.testing.assert_allclose(r,[[1.5,2,2.5],[7.5,8,8.5],[13.5,14,14.5]])
        _,_,r,_=process_grid([0,1,2],[0,10,20],z,{'smooth':'mean','smooth_x':0,'smooth_y':20},'hours','m')
        np.testing.assert_allclose(r,[[4,5,6],[7,8,9],[10,11,12]])
    def test_bilinear_preserves_nodes_and_mask(self):
        x=np.array([0,1,2,100,101]);y=np.array([0,10,20])
        z=(x[None,:]+y[:,None]).astype(float)
        z[1,1]=np.nan;orig=z.copy()
        xx,yy,r,m=process_grid(x,y,z,{'interpolate':2},'hours','m')
        self.assertEqual(m['gaps_x'],1)
        self.assertAlmostEqual(r[np.where(yy==5)[0][0],np.where(xx==100.5)[0][0]],105.5)
        self.assertTrue(np.isnan(r[np.where(yy==5)[0][0],np.where(xx==.5)[0][0]]))
        self.assertTrue(np.isnan(r[:,(xx>2)&(xx<100)]).all())
        np.testing.assert_allclose(r[np.ix_([np.where(yy==i)[0][0] for i in y],[np.where(xx==i)[0][0] for i in x])],orig,equal_nan=True)
        np.testing.assert_allclose(z,orig,equal_nan=True)
        self.assertEqual((xx.min(),xx.max(),yy.min(),yy.max()),(0,101,0,20))
        _,_,pr,m=process_grid(x,y,z,{'interpolate':4,'smooth':'gaussian','smooth_x':8},raw_points=True)
        np.testing.assert_allclose(pr,z,equal_nan=True);self.assertEqual(m['factor'],1)
    def test_smoothing_with_nan_and_descending(self):
        z=np.arange(25,dtype=float).reshape(5,5);z[2,2]=np.nan
        x,y,r,_=process_grid(np.arange(5)[::-1],np.arange(5)[::-1]*10,z,{'smooth':'gaussian','smooth_x':1,'smooth_y':10},'hours','m')
        self.assertTrue(np.isnan(r[2,2]));self.assertEqual(np.isnan(r).sum(),1)
        self.assertEqual(z[0,0],0)
        self.assertLess(r[4,-1],5)
        with self.assertRaises(Problem):process_grid([0,2,1],[0,1],np.ones((2,3)),{})
        with self.assertRaises(Problem):process_grid([0,1,1],[0,1],np.ones((2,3)),{})
        with self.assertRaises(Problem):process_grid(np.arange(300),np.arange(300),np.ones((300,300)),{'interpolate':3})
        np.testing.assert_array_equal(axis_scale(np.array([0,1,3]),'unknown')[0],[0,1,2])
        np.testing.assert_allclose(axis_scale(np.array([0,1000,2000]),'pa')[0],[0,.1,.2])
    def test_independent_physical_maximum_steps(self):
        x=np.array([0.,3600,10800,46800,50400]);y=np.array([0.,10,25])
        z=x[None,:]/3600+y[:,None];z[1,1]=np.nan;raw=z.copy()
        xx,yy,a,m=process_grid(x,y,z,{'refine_mode':'step','step_x':.75,'step_y':6},'','m',True)
        # 1h and 2h original intervals subdivide into 2 and 3 intervals,
        # respectively; the 10h outage remains completely masked.
        for seg in [xx[xx<=10800],xx[xx>=46800]]:
            self.assertLessEqual(np.diff(seg).max(),.75*3600+1e-6)
        self.assertLessEqual(np.diff(yy).max(),6+1e-6)
        self.assertTrue(np.isnan(a[:,(xx>10800)&(xx<46800)]).all())
        np.testing.assert_allclose(a[np.ix_([np.where(yy==i)[0][0] for i in y],[np.where(xx==i)[0][0] for i in x])],raw,equal_nan=True)
        self.assertEqual([m['step_x'],m['step_y'],m['x_unit'],m['y_unit']],[.75,6,'h','m'])
        self.assertTrue(m['refined']);self.assertEqual(m['refine_mode'],'step')
        xx,yy,a,m=process_grid([0.,1,2],[0.,10,20],np.ones((3,3)),{'interpolate':2,'interpolate_y':1})
        self.assertEqual(a.shape,(3,5))
        xx,yy,a,m=process_grid([0.,1,2],[0.,10,20],np.ones((3,3)),{'refine_mode':'step','step_x':0,'step_y':.5})
        self.assertEqual(a.shape,(5,3));self.assertEqual(m['y_unit'],'样本')
        with self.assertRaises(Problem):process_grid([0.,1,2],[0.,10,20],np.ones((3,3)),{'refine_mode':'step','step_x':1e-20})
    def test_color_exact_ranges_and_bins(self):
        z=np.array([*range(39),80,100,np.nan],float)
        for name,b in [('90',(2,38)),('95',(1,80)),('auto',(0,100))]:
            cs=colorstyle(z,dict(color_range=name),'x')
            self.assertEqual((cs.lo,cs.hi),b)
        c=colorstyle(np.array([-7,10]),dict(color_range='symmetric'),'x')
        self.assertEqual((c.lo,c.hi),(-10,10))
        c=colorstyle(z,dict(color_range='manual',vmin=0,vmax=100,cmap='Custom',discrete=True,color_levels='0,10,70,100',custom_colors='#112233,#778899,#aabbcc',reverse_cmap=True),'x')
        self.assertEqual(c.plot_scale(),[[0.,'#aabbcc'],[.1,'#aabbcc'],[.1,'#778899'],[.7,'#778899'],[.7,'#112233'],[1.,'#112233']])
        _,norm=c.mpl();self.assertEqual(norm([0,9,10,60,70,99,100]).tolist(),[0,0,1,1,2,2,2])
        with self.assertRaises(Problem):colorstyle(z,dict(color_range='manual',vmin=7,vmax=3),'x')
        with self.assertRaises(Problem):colorstyle(z,dict(discrete=True,color_levels='0,3,2'),'x')
        np.testing.assert_array_equal(contour_values(z,{'contour_type':'values','contour_values':'1,2.5,8'},True),[1,2.5,8])

class Rendering(unittest.TestCase):
    def test_same_arrays_colors_levels_and_png(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.nc'
            z=np.array([[0,1,2,100,101],[1,np.nan,3,101,102],[2,3,4,102,103],[3,4,5,103,104]],float)
            with nc.Dataset(path,'w') as f:
                for name,v,unit in [('time',[0,1,2,100,101],'hours since 2025-04-01 00:00:00 +00:00'),('depth',[0,10,20,30],'m')]:
                    f.createDimension(name,len(v));var=f.createVariable(name,'f8',(name,));var[:]=v;var.units=unit
                var=f.createVariable('temperature','f8',('depth','time'),fill_value=-9999);var[:]=np.ma.masked_invalid(z);var.units='degC'
            cfg={'mode':'heat','x':'time','y':'depth','z':'temperature','time':{'enabled':True},'options':{'interpolate':2,'smooth':'mean','smooth_x':2,'smooth_y':10,'color_range':'manual','vmin':0,'vmax':110,'contour_type':'values','contour_values':'1.5,3,101.5','isolines':True,'cmap':'Custom','custom_colors':'#112233,#ccdd44,#dd7733','discrete':True,'color_levels':'0,2,100,110','grid':False}}
            with opened(path) as (vs,_):
                before=vs['temperature'].take().copy();s,p=model(vs,cfg)
                np.testing.assert_allclose(np.asarray(s['data'][0]['z'],float),p['z'],equal_nan=True)
                self.assertEqual(s['data'][0]['colorscale'],p['style'].plot_scale())
                self.assertEqual(s['data'][0]['zmin'],p['style'].lo);self.assertEqual(s['data'][0]['zmax'],p['style'].hi)
                self.assertEqual(s['display']['contours'],[1.5,3,101.5]);self.assertEqual(s['display']['color_unit'],'温度 (°C)')
                self.assertFalse(s['layout']['xaxis']['showgrid']);self.assertFalse(p['grid'])
                self.assertEqual(s['display']['x_unit'],'h');self.assertEqual(s['display']['y_unit'],'m')
                self.assertEqual(s['display']['raw_missing'],1);self.assertTrue(np.isnan(p['z'][:,(p['x']>p['x'][0]+7200)&(p['x']<p['x'][0]+360000)]).all())
                self.assertEqual(summarize(vs['temperature'].take())['valid'],19)
                np.testing.assert_allclose(vs['temperature'].take(),before,equal_nan=True)
                for mode in ['cells','filled','contour','both','points']:
                    cfg['options']['render_style']=mode
                    s,p=model(vs,cfg)
                    rawpng=png(p);self.assertEqual(rawpng[:8],b'\x89PNG\r\n\x1a\n')
                    im=imread(io.BytesIO(rawpng));self.assertGreater(len(rawpng),10000)
                    if mode in ('cells','filled','both','points'):
                        pixel=np.array([17,34,51])/255
                        self.assertTrue(np.any(np.all(np.isclose(im[:,:,:3],pixel,atol=.001),axis=2)),mode)
                    if mode=='points':self.assertEqual(s['display']['factor'],1);self.assertEqual(len(s['data'][0]['x']),19)
                    if mode in ('filled','both'):self.assertTrue(p['bands'])
                np.testing.assert_allclose(vs['temperature'].take(),before,equal_nan=True)
if __name__=='__main__':unittest.main()
