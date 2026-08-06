#include"stdafx.h"
#include "m273n.h"
//#include "f110a.h"
// extern float cmalfa_5[4][7],cnalfa_5[4][7];
double cllda_test;
extern double d_j, Del_tm, Del_t, tberr_2, t_burn_2, xbc_y_2, xbc_z_2;
extern int test, f_100, motor_flag, rocket, vb;
// extern double d_j;
double ch_df[4], ch_al[4], cb_df[4], cb_al[4], hing_mom[4], bend_mom[4],
    h_f[4], b_f[4];
double forcc, torqc, ddv, xcg_y = 0, xcg_z = 0, torq2;
double l_rail2 = 7.9 - 4.65;
double x_laun;
double l_launcher, delta_y_l, tipoff;
extern int launch2, launch_mod;
extern double K_test, l_rail, xcg1, xcg2_1, xbc_er, xbc_y, xbc_z;
double ren;
double ff[4];
double cnqb, cnqa, cad1, cad2, cad3, cad4;
double cnb, cmb, cmde, cmdr, cndr, cnde, cna, cma;
// float interpoldw(float m,float a,float mx[8][12]);
// float interpold(float m,float a,float mx[5][12]);
extern double tsep;
extern int dist, motor1_state,motor2_state;//fcu;

float interpol3cm(float d, float m, float a, float mx[7][10][9]) {
   // float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
   // float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2., 3., 4., 6., 7., 8.};
   // float ren_t[9] = {1e5, 5e5, 1e6, 3e6, 5e6, 7e6, 1e7, 7e7 ,1e8};

   ////if(motor_flag==1)
   ////float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

   // if (d < 1e5)
      // d = 1e5;
   // if (d > 1e8)
      // d = 1e8;
   // int ma = 7, mm = 10, md = 9, i, j, k;
    float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
   float mach_t[10] = { 0.3,0.5	,0.8,1.2,2,3,4,6,	7,	8};
  

   //float ren_t[5] = {30e4, 50e4, 10e5, 10e6, 10e7};
   float ren_t[9] = {1e5, 5e5, 1e6, 3e6, 5e6, 7e6, 1e7, 7e7, 1e8};

  
   // if(motor_flag==1)
   // float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

   if (d < 1e5)
      d = 1e5;
    if (d > 1e8)
      d = 1e8;
   int ma = 7, mm = 10, md = 9, i, j, k;
   float c1, c2, c3, c4, c5, c6, c, S = 0;

   S = (d >= 0) ? 0 : (d = -d);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   for (k = 1; k < md && d > ren_t[k]; k++);
   k = (--k == md - 1) ? md - 2 : k;
   c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c = c3 + (c6 - c3) * (d - ren_t[k]) / (ren_t[k + 1] - ren_t[k]);
   return (S) ? -c : c;
}

float interpol3cw(float d, float m, float a, float mx[7][10][5]) {
   float angle_t[7] = {0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.201, 2.0, 3.0, 5.0, 7.0, 9.0, 11.0};
   //float ren_t[5] = {3e5, 5e5, 1e6, 1e7, 5e8};
   float ren_t[5] = {3e4, 5e4, 1e5, 1e6, 1e7};

   // if(motor_flag==1)
   // float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

   if (d < 1e5)
      d = 1e5;
   if (d > 1e7)
      d = 1e7;
   int ma = 7, mm = 10, md = 7, i, j, k;
   float c1, c2, c3, c4, c5, c6, c, S = 0;

   S = (d >= 0) ? 0 : (d = -d);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   for (k = 1; k < md && d > ren_t[k]; k++);
   k = (--k == md - 1) ? md - 2 : k;
   c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c = c3 + (c6 - c3) * (d - ren_t[k]) / (ren_t[k + 1] - ren_t[k]);
   return (S) ? -c : c;
}

float interpol3cwf(float d, float m, float a, float mx[7][10][9]) {
   float angle_t[7] = {0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0};
   //float ren_t[5] = {30e4, 50e4, 10e5, 10e6, 10e7};
   //float ren_t[9] = {1e5,5e5,1e6,3e6,5e6,7e6,1e7,7e7,1e8};
   float ren_t[9] = {1e5, 5e5, 1e6, 3e6, 5e6, 7e6, 1e7, 7e7, 1e8};
   // if(motor_flag==1)
   // float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

   if (d < 1e5)
      d = 1e5;
   if (d > 1e8)
      d = 1e8;
   int ma = 7, mm = 10, md = 9, i, j, k;
   float c1, c2, c3, c4, c5, c6, c, S = 0;

   S = (d >= 0) ? 0 : (d = -d);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   for (k = 1; k < md && d > ren_t[k]; k++);
   k = (--k == md - 1) ? md - 2 : k;
   c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c = c3 + (c6 - c3) * (d - ren_t[k]) / (ren_t[k + 1] - ren_t[k]);
   return (S) ? -c : c;
}

float interpol3rm(float d, float m, float a, float mx[7][10][4]) {
   float angle_t[7] = {0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0};
   float def_t[4] = {0.0, 5.0, 10.0, 15.0};

   // if(motor_flag==1)
   // float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

   // if(d<1e5) d=1e5;
   // if(d>6e7) d=6e7;
   int ma = 7, mm = 10, md = 4, i, j, k;
   float c1, c2, c3, c4, c5, c6, c, S = 0;

   S = (d >= 0) ? 0 : (d = -d);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   for (k = 1; k < md && d > def_t[k]; k++);
   k = (--k == md - 1) ? md - 2 : k;
   c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c = c3 + (c6 - c3) * (d - def_t[k]) / (def_t[k + 1] - def_t[k]);
   return (S) ? -c : c;
}

float interpol3rw(float d, float m, float a, float mx[7][10][4]) {
   float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
	float mach_t[10]={0.3,0.5,0.8,1.2,2.,3.,4.,6.,7.,8.};
   float def_t[4] = {0., 5., 10., 15.};

   // if(motor_flag==1)
   // float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};
//	if (m<0.3) m=0.3;
   // if(d<1e5) d=1e5;
   // if(d>6e7) d=6e7;
   
	if (m<0.3) m=0.3;
	if (m>8.0) m=8.0;

	//if (fabs(a)>20.) a=20.*sign(a);

   int ma = 7, mm = 10, md = 4, i, j, k;
   float c1, c2, c3, c4, c5, c6, c, S = 0;

   S = (d >= 0) ? 0 : (d = -d);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   for (k = 1; k < md && d > def_t[k]; k++);
   k = (--k == md - 1) ? md - 2 : k;
   c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
       (m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
   c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   c = c3 + (c6 - c3) * (d - def_t[k]) / (def_t[k + 1] - def_t[k]);
   return (S) ? -c : c;
}

float interpolm(float m, float a, float mx[7][12]) {
   float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
   float mach_t[12] = {0.3, 0.5, 0.8, 1.2, 1.5, 2., 5., 6., 7., 10., 11., 12.};

   int ma = 7, mm = 12, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolm_(float m, float a, float mx[7][10]) {
   float angle_t[7] = {1e5, 5e5, 1e6, 3e6, 5e6, 7e6, 1e7};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.2,  2., 3.,  4., 6., 7., 8.};

   int ma = 7, mm = 10, i, j;
if (m<0.3) m=0.3;
  if (m>8.) m=8.;

if (a<1e5) a=1e5;
  if (a>1e7) a=1e7;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolmd(float m, float a, float mx[7][10]) {
   float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
   float mach_t[10] = {0.3,0.5,0.8,1.2,2.,3.,4.,6.,7.0,8.0};

   int ma = 7, mm = 10, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a); 
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolw(float m, float a, float mx[7][9]) {
   float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
   float mach_t[9] = {1.2, 2., 3., 5., 7., 9., 11., 13., 15.};

   int ma = 7, mm = 9, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolw2(float m, float a, float mx[7][10]) 
{
	float angle_t[7]={0.,2.,4.,8.,12.,16.,20.};
	float mach_t[10]={0.3,0.5,0.8,1.2,2.,3.,4.,6.,7.0,8.0};

   int ma = 7, mm = 10, i, j;
	if (m<0.3) m=0.3;
	if (m>8.) m=8;

	//if (fabs(a)>24.) a=24.*sign(a);

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

//float interpolw2_(float m, float a, float mx[7][6]) 
float interpolw2_(float m, float a, float mx[7][10]) 
{
  // float angle_t[7] = {0.,20.,40., 60., 80., 160.,180.};
   //float mach_t[10] = {3., 5., 7., 9., 12.,15.};
   float angle_t[7] =  {0., 2., 4., 8., 12., 16., 20.};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2., 3., 4., 6., 7., 8.};
   //float mach_t[5] = {3., 5., 7., 9., 15.};

   int ma = 7, mm = 10, i, j;
	if (m<0.3) m=0.3;
	if (m>8.) m=8.;
	//if (m>15.) m=15;
	
	if (fabs(a)>20.) a=20.*sign(a);


   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpol_hb(float m, float a, float mx[7][10]) {
   float angle_t[7] = {0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0};
   float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0};

   int ma = 7, mm = 10, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolw_(float m, float a, float mx[7][10]) {
   float angle_t[7] = {0., 2., 4., 8., 12., 16., 20.};
      float mach_t[10] = {0.3, 0.5, 0.8, 1.2, 2., 3., 4., 6., 7. ,8.};

   int ma = 7, mm = 10, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolwd(float m, float a, float mx[8][9]) {
   float angle_t[8] = {0., 2., 4., 8., 12., 16., 20., 24.};
   float mach_t[9] = {1.2, 2., 3., 5., 7., 9., 11., 13., 15.};

   int ma = 8, mm = 9, i, j;

   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > angle_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
   return (S) ? -c : c;
}

float interpolmo(float m, float a, float mx[6][12]) {
	float angle_t[6]={0.,5.,10.,30.,50.,90.};
	float mach_t[12] = {0.3, 0.5, 0.8, 1.2, 1.5, 2., 5., 6., 7., 10., 11., 12.};

	int ma = 6, mm = 12, i, j;

	float c1, c2, c, S = 0;
	S = (a >= 0) ? 0 : (a = -a);
	for (i = 1; i < ma && a > angle_t[i]; i++);
	i = (--i == ma - 1) ? ma - 2 : i;
	for (j = 1; j < mm && m > mach_t[j]; j++);
	j = (--j == mm - 1) ? mm - 2 : j;
	c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
		(mach_t[j + 1] - mach_t[j]);
	c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
		(mach_t[j + 1] - mach_t[j]);
	c = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
	return (S) ? -c : c;
}
float interpol33m(float d, float m, float a, float mx[7][12][5]) {
	//float angle_t[8] = {0., 2., 4., 8., 12., 16., 20.,24.};
	float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};
	float mach_t[12] = {0.3,0.5,0.8,1.201,1.5,2.,3.,5.,6.,7.,10.,12.};
	float ren_t[5] = {1e5, 5e5, 1e6, 1e7, 6e7};

	 //if(motor_flag==1)
	 //float angle_t[7]={0.,5.,10.,20.,30.,50.,90.};

	if (d < 1e5)	d = 1e5;
	if (d > 6e7)	d = 6e7;
	int ma = 7, mm = 12, md = 5, i, j, k;
	float c1, c2, c3, c4, c5, c6, c, S = 0;

	S = (d >= 0) ? 0 : (d = -d);
	for (i = 1; i < ma && a > angle_t[i]; i++);
	i = (--i == ma - 1) ? ma - 2 : i;
	for (j = 1; j < mm && m > mach_t[j]; j++);
	j = (--j == mm - 1) ? mm - 2 : j;
	for (k = 1; k < md && d > ren_t[k]; k++);
	k = (--k == md - 1) ? md - 2 : k;
	c1 = mx[i][j][k] + (mx[i][j + 1][k] - mx[i][j][k]) * (m - mach_t[j]) /
		(mach_t[j + 1] - mach_t[j]);
	c2 = mx[i + 1][j][k] + (mx[i + 1][j + 1][k] - mx[i + 1][j][k]) *
		(m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
	c3 = c1 + (c2 - c1) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
	c4 = mx[i][j][k + 1] + (mx[i][j + 1][k + 1] - mx[i][j][k + 1]) *
		(m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
	c5 = mx[i + 1][j][k + 1] + (mx[i + 1][j + 1][k + 1] - mx[i + 1][j][k + 1]) *
		(m - mach_t[j]) / (mach_t[j + 1] - mach_t[j]);
	c6 = c4 + (c5 - c4) * (a - angle_t[i]) / (angle_t[i + 1] - angle_t[i]);
	c = c3 + (c6 - c3) * (d - ren_t[k]) / (ren_t[k + 1] - ren_t[k]);
	return (S) ? -c : c;
}


void M_aero(double sound_speed, double dens, double vbwb[3], double wibb[3],
    double fab[3], double mab[3]) {

   v = mag(3, vbwb);
   mach = v / sound_speed;
   
   if (mach <=0.3 && sepflg==1) mach=0.3;
   if (mach >8. && sepflg==1) mach=8.;
   
   
   dynpres = 0.5 * dens * v * v;

   //if (t > t_burn + tberr + d_j) 
	if (((sepflg) &&(!motor_flag))||sepflg2)
   {
      Aref = D_body = 0.123785819;
   }
   else {
      D_body = 0.397;
      Aref = 0.25 * D_body * D_body * M_PI;
   }

   forcc = dynpres * Aref;
   // forcc=q*1.e4*Aref;
   // Calculate the drag force of missile on the launcher .
   l_launcher = sqrt(rmf[0] * rmf[0] + rmf[1] * rmf[1]);
   twm(1, mi2l, rmf, rml);
   twm(1, mi2l, vmf, vml);

   if (launch_mod == 0) {
      if (l_launcher < 1.35) // 1.8
      {
         alfa = betta = tipoff = 0.0;
         delta_y_l = rml[1]; // +(Xt-xbc)*sin(tipoff);
         fab[0] = sign(vbwb[0]) * interpolm_(mach, ren, caalfam) * forcc -
             (sin(Teta_launch) + 0.1 * cos(Teta_launch)) * (mass * 9.81);
         
		 if (fabs(fab[0]) >= fabs(ftb[0]))
            ftb[0] = fab[0] * sign(fab[0]);
         fab[1] = fab[2] = mab[0] = mab[1] = mab[2] = ftb[1] = ftb[2] = 0.0;
         Gi[0] = Gi[1] = Gi[2] = mtb[0] = mtb[1] = mtb[2] = dy[6] = dy[7] =
             dy[8] = 0.0;
         return;
      }
      else {
         tipoff = Teta_launch - tetam;
         delta_y_l = rml[1]; // +(Xt-xbc)*sin(tipoff);//markaze do jenaghi
         if (launch2 == 1)
            delta_y_l = rml[1] + (Xt - xbc) * sin(tipoff);
         // up  end of missile
         if (launch2 == 2)
            delta_y_l = rml[1]; // +(.6*Xt-xbc)*sin(tipoff);//down  cg-end
      }
   }

   if (launch_mod == 1) {
      if (l_launcher < l_rail) {
         if (l_launcher < l_rail - 2.3) {
            tipoff = alfa = betta = 0.0;
            fab[0] = sign(vbwb[0]) * interpolm_(mach, ren, caalfam) * forcc -
                (sin(Teta_launch) + 0.1 * cos(Teta_launch)) * (mass * 9.81);
           // fab[0] =-4.;
			if (fabs(fab[0]) >= fabs(ftb[0]))
               ftb[0] = fab[0] * sign(fab[0]);
            fab[1] = fab[2] = mab[0] = mab[1] = mab[2] = ftb[1] = ftb[2] = 0.0;
            Gi[0] = Gi[1] = Gi[2] = mtb[0] = mtb[1] = mtb[2] = dy[6] = dy[7] =dy[8] = 0.0;
            return;
         }
         else {
            tipoff = Teta_launch - tetam;
            alfa = -atan2(vbwb[1], vbwb[0]) * r2d;
            betta = 0.0;
            delta_y_l = rml[1] + 0.5 * 3.0 * sin(tipoff);
            // markaze do jenaghi
            // delta_y_l=rml[1]+(l_rail-l_launcher)*sin(tipoff);//markaze do jenaghi
            // if(launch==1)	delta_y_l=rml[1]+0.8*sin(tipoff);//up  end of missile
            // if(launch==2)	delta_y_l=rml[1]+0.5*4.65*sin(tipoff);//down  cg-end

            fab[0] = sign(vbwb[0]) * interpolm_(mach, ren, caalfam) * forcc -
                (sin(Teta_launch) + 0.1 * cos(Teta_launch) * 0.5) *(mass * 9.81);
          // fab[0] =-4.;
		   if (fabs(fab[0]) >= fabs(ftb[0]))
               ftb[0] = fab[0] * sign(fab[0]);
            fab[2] = mab[0] = mab[1] = ftb[1] = ftb[2] = 0.0;
            Gi[2] = mtb[0] = mtb[1] = dy[6] = dy[7] = 0.0;
            x_laun = xbc + L_body - xcg2_1 - 0.8;
            // faseleye markaze jerm ta jenaghiye aghab
            mab[2] = -mass * magg * cos(tetam) * x_laun -(0.1 * cos(Teta_launch) * 0.5 * mass * 9.81 * x_laun);
			mab[2] *=1;
            return;
         }
      }
      else {
         tipoff = Teta_launch - tetam;
         delta_y_l = rml[1] + 0.5 * 3.0 * sin(tipoff); // markaze do jenaghi
      }
	  

   }
   // ##################################################################
 //  if (s_s>1)y[30] = y[31] = y[32] = y[33] = y[38]=y[36]=0;

   //	 if((rocket && s_s>1) ||(motor_flag && sepflg))// && sepflg)	
     // y[30]=y[31]=y[32]=y[33]=0.;





 if(rocket && s_s>0 )//|| sepflg2)// && sepflg)  
   {
      y[30]=y[31]=y[32]=y[33]=0.;
    //StopCtrlCmd=1;
   }

    // if((rocket && s_s>1)) 
    // y[38]=y[36]=0;//y[30]=y[31]=y[32]=y[33]=
   // if(s_s>3)
  //  y[30]=y[31]=y[32]=y[33]=0.;

	//if((motor_flag && sepflg))
	//	y[30]=y[31]=y[32]=y[33]=0.;
	
   double kk,alfaa,alfabb,bettaa;
   // if (stage == 6)
   // K_test = 0.6;

   dele = K_test * 0.25 * (-y[30] - y[31] + y[32] + y[33]) * r2d;
   delr = K_test * 0.25 * (-y[30] + y[31] + y[32] - y[33]) * r2d;
   dela = K_test * 0.25 * (y[30] + y[31] + y[32] + y[33]) * r2d;

   alfa = -atan2(vbwb[1], vbwb[0]) * r2d;
   alfab = atan2(sqrt(vbwb[1] * vbwb[1] + vbwb[2] * vbwb[2]), vbwb[0]) * r2d;
   betta = atan2(vbwb[2], vbwb[0]) * r2d;
   
    alfaa = -atan2(vbwb[1], vbwb[0]) * r2d;
   alfabb = atan2(sqrt(vbwb[1] * vbwb[1] + vbwb[2] * vbwb[2]), vbwb[0]) * r2d;
   bettaa = atan2(vbwb[2], vbwb[0]) * r2d;


   if(fabs(alfab)>20.0)alfab=20.0*sign(alfab);
  if(fabs(alfa)>20.0)alfa=20.0*sign(alfa);
  if(fabs(betta)>20.0)betta=20.0*sign(betta);
  
  
   if(fabs(alfabb)>135.0)alfab=135.0*sign(alfabb);
  if(fabs(alfaa)>135.0)alfa=135.0*sign(alfaa);
  if(fabs(bettaa)>135.0)betta=135.0*sign(bettaa);
   /*
  // if (s_s>4)   
   if (sepflg2)
   {
	if(fabs(alfab)>24.0)alfab=24.0*sign(alfab);
	if(fabs(alfa)>24.0)alfa=24.0*sign(alfa);
	if(fabs(betta)>24.0)betta=24.0*sign(betta);
   }//*/
	   

   ddv = D_body / (2. * v) * r2d;
   torqc = forcc * D_body;
   torq2 = dynpres * 0.1 * 0.1;
   // if (t < (t_burn + tberr + Del_tm)) {
  // if (t < tsep) 
	if (sepflg==0)
   {
      //if (t < (t_burn + tberr))
      if (motor1_state==1)//fcu
         ca =1 * interpol3cm(ren, mach, fabs(alfab), CxArrayoncm);
       else
       ca = 1 *interpol3cm(ren, mach, fabs(alfab), CxArrayofcm);

      cad1 = interpolmd(mach, fabs(y[30] * r2d), cadeltam) / 4.;
      cad2 = interpolmd(mach, fabs(y[31] * r2d), cadeltam) / 4.;
      cad3 = interpolmd(mach, fabs(y[32] * r2d), cadeltam) / 4.;
      cad4 = interpolmd(mach, fabs(y[33] * r2d), cadeltam) / 4.;

      cma = interpolmd(mach, alfa, cmalfam);
      cmb = interpolmd(mach, betta, cmalfam);
      cna = interpolmd(mach, alfa, cnalfam);
      cnb = interpolmd(mach, betta, cnalfam);
      cmqa = interpolmd(mach, fabs(alfa), cmqalfam);
      cmqb = interpolmd(mach, fabs(betta), cmqalfam);
      cnqa = interpolmd(mach, fabs(alfa), cnqalfam);
      cnqb = interpolmd(mach, fabs(betta), cnqalfam);
      cmde = interpolmd(mach, dele, cmdeltam);
      cmdr = interpolmd(mach, delr, cmdeltam);
      cnde = interpolmd(mach, dele, cndeltam);
      cndr = interpolmd(mach, delr, cndeltam);
      cllp = interpolmd(mach, fabs(alfab), clpm);

      cllda = interpol3rm(dela, mach, fabs(alfab), DeltaArrayrm);
   }
   	else if(motor_flag)
	{

		ca = 1 *interpol33m(ren, mach, fabs(alfab), CxArrayofcmo);

		cad1 = cad2 = cad3 = cad4 = 0;

		cma = interpolmo(mach, alfa, cmalfamo);
		cmb = interpolmo(mach, betta, cmalfamo);
		cna = interpolmo(mach, alfa, cnalfamo);
		cnb = interpolmo(mach, betta, cnalfamo);
		cmqa = interpolmo(mach, fabs(alfa), cmqalfamo);
		cmqb = interpolmo(mach, fabs(betta), cmqalfamo);
		cnqa = interpolmo(mach, fabs(alfa), cnqalfamo);
		cnqb = interpolmo(mach, fabs(betta), cnqalfamo);
		cmde = cmdr = cnde = cndr = 0;
		cllp = 0;//interpolwd(mach, fabs(alfab), clpw);

		cllda = 0;

	}
   else 
   {
      //if (t > (Del_t) && t < (t_burn_2 + tberr_2 + Del_t))
      //if ( t < (t_burn_2 + tberr_2 + Del_t))
      if (motor2_state==1)//fcu
         ca =1 * interpol3cw(ren, mach, fabs(alfab), CxArrayoncw);
      else
         ca =1 * interpol3cwf(ren, mach, fabs(alfab), CxArrayofcw);
/*
      cad1 = interpolw2(mach, fabs(y[30] * r2d), cadeltaw) / 4.;
      cad2 = interpolw2(mach, fabs(y[31] * r2d), cadeltaw) / 4.;
      cad3 = interpolw2(mach, fabs(y[32] * r2d), cadeltaw) / 4.;
      cad4 = interpolw2(mach, fabs(y[33] * r2d), cadeltaw) / 4.;
//*/
       cad1 = interpolw2_(mach, fabs(y[30] * r2d), cadeltaw) / 4.;
      cad2 = interpolw2_(mach, fabs(y[31] * r2d), cadeltaw) / 4.;
      cad3 = interpolw2_(mach, fabs(y[32] * r2d), cadeltaw) / 4.;
      cad4 = interpolw2_(mach, fabs(y[33] * r2d), cadeltaw) / 4.;


      cma = interpolw_(mach, alfaa, cmalfaw);
      cmb = interpolw_(mach, bettaa, cmalfaw);
      cna = interpolw_(mach, alfaa, cnalfaw);
      cnb = interpolw_(mach, bettaa, cnalfaw);
      cmqa = interpolw2(mach, fabs(alfa), cmqalfaw);
      cmqb = interpolw2(mach, fabs(betta), cmqalfaw);
      cnqa = interpolw2(mach, fabs(alfa), cnqalfaw);
      cnqb = interpolw2(mach, fabs(betta), cnqalfaw);
      cmde = interpolw2(mach, dele, cmdeltaw);
      cmdr = interpolw2(mach, delr, cmdeltaw);
      cnde = interpolw2(mach, dele, cndeltaw);
      cndr = interpolw2(mach, delr, cndeltaw);
      cllp = interpolw2(mach, fabs(alfab), clpw);

      cllda = interpol3rw(dela, mach, fabs(alfab), DeltaArrayrw);
    //double xbc_ere=1.51265- 1.43;
    //double  SMD = ((cnde)?(cmde*D_body/(cnde)-xbc_ere):0)/D_body;
  //double SM1 = ((cna)?(cma*D_body/(cna)-xbc_ere):0)/D_body;
 
 if (motor2_state!=1 && motor2_state!=2 && s_s>2)
                 {
   //  cma=SM1*cna;
    // cmde=SMD*cnde;
                   }

          if (rocket || StopCtrlCmd)  cmde=cmdr=cnde=cndr=cllda=0;

   }
     /* else //if(sepflg2==0)
   {

      ca = 1. * interpol3cwf(ren, mach, fabs(alfab), CxArrayofcw2);

      cad1 = cad2 = cad3 = cad4 = 0;

      cma = interpolw2(mach, alfa, cmalfaw2);
      cmb = interpolw2(mach, betta, cmalfaw2);
      cna = interpolw2(mach, alfa, cnalfaw2);
      cnb = interpolw2(mach, betta, cnalfaw2);
      cmqa = interpolw2(mach, fabs(alfa), cmqalfaw2);
      cmqb = interpolw2(mach, fabs(betta), cmqalfaw2);
      cnqa = interpolw2(mach, fabs(alfa), cnqalfaw2);
      cnqb = interpolw2(mach, fabs(betta), cnqalfaw2);
      cmde = 0;//interpolw2(mach, dele, cmdeltaw);
      cmdr = 0;//interpolw2(mach, delr, cmdeltaw);
      cnde = 0;//interpolw2(mach, dele, cndeltaw);
      cndr = 0;//interpolw2(mach, delr, cndeltaw);
      cllp = 0;//interpolw2(mach, fabs(alfab), clpw);

      cllda = 0;//interpol3rw(dela, mach, fabs(alfab), DeltaArrayrw);
	  
	  if (aero_flg)
	  {
		cma = interpolw2_(mach, alfa, cmalfaw2_);
		cmb = interpolw2_(mach, betta, cmalfaw2_);
		cna = interpolw2_(mach, alfa, cnalfaw2_);
		cnb = interpolw2_(mach, betta, cnalfaw2_);

		cmqa = interpolw2_(mach, fabs(alfa), cmqalfaw2_);
		cmqb = interpolw2_(mach, fabs(betta), cmqalfaw2_);
		cnqa = interpolw2_(mach, fabs(alfa), cnqalfaw2_);
		cnqb = interpolw2_(mach, fabs(betta), cnqalfaw2_);
	  }
	  

   }//*/

   ch_df[0] = interpol_hb(mach, (-y[30] * r2d), cH_d);
   ch_df[1] = interpol_hb(mach, (-y[31] * r2d), cH_d);
   ch_df[2] = interpol_hb(mach, (+y[32] * r2d), cH_d);
   ch_df[3] = interpol_hb(mach, (+y[33] * r2d), cH_d);

   cb_df[0] = interpol_hb(mach, (-y[30] * r2d), cB_d);
   cb_df[1] = interpol_hb(mach, (-y[31] * r2d), cB_d);
   cb_df[2] = interpol_hb(mach, (+y[32] * r2d), cB_d);
   cb_df[3] = interpol_hb(mach, (+y[33] * r2d), cB_d);


	for(int i=0;i<4;i++){
		cb_al[i] = interpol_hb(mach, 0. * (alfa + betta), cB_a);
		ch_al[i] = interpol_hb(mach, 0. * (alfa + betta), cH_a);
	}
	for(int i=0;i<4;i++){
		hing_mom[i] = torq2 * (ch_df[i] + ch_al[i]);
		bend_mom[i] = torq2 * (cb_df[i] + cb_al[i]);
		h_f[i] = max(fabs(hing_mom[i]), h_f[i]);
		b_f[i] = max(fabs(bend_mom[0]), b_f[i]);
	}
///*
 
   cx = -ca - cad1 - cad2 - cad3 - cad4;
   cll = -cllda + cllp * wibb[0] * ddv;
   cy = cna + cnqa * wibb[2] * ddv + cnde;
   cz = -cnb - cnqb * wibb[1] * ddv - cndr;
   cln = cmb + cmdr + cmqb * wibb[1] * ddv;
   cm = cma + cmde + cmqa * wibb[2] * ddv;

   fab[0] = forcc * cx*1.;
   fab[1] = forcc * cy;
   fab[2] = forcc * cz;
   // mab[0]=torqc*cll;
   // mab[1]=torqc*cln;
   // mab[2]=torqc*cm;
   if (t < (t_burn + tberr + Del_tm) ) 
   {
      xbc_y = xbc_y_2;
      xbc_z = xbc_z_2;
   }
   if(sepflg2)	xbc_y=xbc_z=xcg_y=xcg_z=0.;
   mab[0] = torqc * cll + fab[1] * xcg_z + fab[2] * xcg_y;
   mab[1] = torqc * cln + fab[0] * xcg_z;
   mab[2] = torqc * cm - fab[0] * xcg_y;
 }



int ReadFile3Drm(char *filename, float ax[7], float ay[10], float az[4],
    float f_xyz[7][10][4], int *nx, int *ny, int *nz) {

   FILE *f;
   int i, j, k, ni, nj, nk;
   float temp1;
   char s[30];
   if ((f = fopen(filename, "r")) == NULL) {
      clrscr();
      printf("\nfile %s Not Found\n", filename);
      getch();
      return -1;
   }
   fscanf(f, "%d %d %d\n", &ni, &nj, &nk);
   f_xyz[0][0][0] = 0.;
   for (i = 0; i < ni - 1; i++) {
      fscanf(f, "%f", &temp1);
      ax[i] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ax[ni - 1] = temp1;

   for (j = 0; j < nj - 1; j++) {
      fscanf(f, "%f", &temp1);
      ay[j] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ay[nj - 1] = temp1;

   for (k = 0; k < nk - 1; k++) {
      fscanf(f, "%f", &temp1);
      az[k] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   az[nk - 1] = temp1;

   for (k = 0; k < nk; k++) {
      fscanf(f, "%s", s);
      for (i = 0; i < ni; i++) {
         for (j = 0; j < nj - 1; j++) {

            fscanf(f, "%f", &temp1);
            f_xyz[i][j][k] = temp1;
         }
         fscanf(f, "%f\n", &temp1);
         f_xyz[i][nj - 1][k] = temp1; // j=  MachArray => colomn
      } // ni= AlfaArray =>row
      // k = reinolds Array
   }

   if (fclose(f) == EOF)
      return -1;

   *nx = ni;
   *ny = nj;
   *nz = nk;
   fclose(f);
   return 0;
}

int ReadFile3Dcm(char *filename, float ax[7], float ay[10], float az[9],
    float f_xyz[7][10][9], int *nx, int *ny, int *nz) {

   FILE *f;
   int i, j, k, ni, nj, nk;
   float temp1;
   char s[30];
   if ((f = fopen(filename, "r")) == NULL) {
      clrscr();
      printf("\nfile %s Not Found\n", filename);
      getch();
      return -1;
   }
   fscanf(f, "%d %d %d\n", &ni, &nj, &nk);
   f_xyz[0][0][0] = 0.;
   for (i = 0; i < ni - 1; i++) {
      fscanf(f, "%f", &temp1);
      ax[i] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ax[ni - 1] = temp1;

   for (j = 0; j < nj - 1; j++) {
      fscanf(f, "%f", &temp1);
      ay[j] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ay[nj - 1] = temp1;

   for (k = 0; k < nk - 1; k++) {
      fscanf(f, "%f", &temp1);
      az[k] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   az[nk - 1] = temp1;

   for (k = 0; k < nk; k++) {
      fscanf(f, "%s", s);
      for (i = 0; i < ni; i++) {
         for (j = 0; j < nj - 1; j++) {

            fscanf(f, "%f", &temp1);
            f_xyz[i][j][k] = temp1;
         }
         fscanf(f, "%f\n", &temp1);
         f_xyz[i][nj - 1][k] = temp1; // j=  MachArray => colomn
      } // ni= AlfaArray =>row
      // k = reinolds Array
   }

   if (fclose(f) == EOF)
      return -1;

   *nx = ni;
   *ny = nj;
   *nz = nk;
   fclose(f);
   return 0;
}

int ReadFile3Drw(char *filename, float ax[7], float ay[10], float az[4],
    float f_xyz[7][10][4], int *nx, int *ny, int *nz) {

   FILE *f;
   int i, j, k, ni, nj, nk;
   float temp1;
   char s[30];
   if ((f = fopen(filename, "r")) == NULL) {
      clrscr();
      printf("\nfile %s Not Found\n", filename);
      getch();
      return -1;
   }
   fscanf(f, "%d %d %d\n", &ni, &nj, &nk);
   f_xyz[0][0][0] = 0.;
   for (i = 0; i < ni - 1; i++) {
      fscanf(f, "%f", &temp1);
      ax[i] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ax[ni - 1] = temp1;

   for (j = 0; j < nj - 1; j++) {
      fscanf(f, "%f", &temp1);
      ay[j] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ay[nj - 1] = temp1;

   for (k = 0; k < nk - 1; k++) {
      fscanf(f, "%f", &temp1);
      az[k] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   az[nk - 1] = temp1;

   for (k = 0; k < nk; k++) {
      fscanf(f, "%s", s);
      for (i = 0; i < ni; i++) {
         for (j = 0; j < nj - 1; j++) {

            fscanf(f, "%f", &temp1);
            f_xyz[i][j][k] = temp1;
         }
         fscanf(f, "%f\n", &temp1);
         f_xyz[i][nj - 1][k] = temp1; // j=  MachArray => colomn
      } // ni= AlfaArray =>row
      // k = reinolds Array
   }

   if (fclose(f) == EOF)
      return -1;

   *nx = ni;
   *ny = nj;
   *nz = nk;
   fclose(f);
   return 0;
}

int ReadFile3Dcw(char *filename, float ax[7], float ay[10], float az[5],
    float f_xyz[7][10][5], int *nx, int *ny, int *nz) {

   FILE *f;
   int i, j, k, ni, nj, nk;
   float temp1;
   char s[30];
   if ((f = fopen(filename, "r")) == NULL) {
      clrscr();
      printf("\nfile %s Not Found\n", filename);
      getch();
      return -1;
   }
   fscanf(f, "%d %d %d\n", &ni, &nj, &nk);
   f_xyz[0][0][0] = 0.;
   for (i = 0; i < ni - 1; i++) {
      fscanf(f, "%f", &temp1);
      ax[i] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ax[ni - 1] = temp1;

   for (j = 0; j < nj - 1; j++) {
      fscanf(f, "%f", &temp1);
      ay[j] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ay[nj - 1] = temp1;

   for (k = 0; k < nk - 1; k++) {
      fscanf(f, "%f", &temp1);
      az[k] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   az[nk - 1] = temp1;

   for (k = 0; k < nk; k++) {
      fscanf(f, "%s", s);
      for (i = 0; i < ni; i++) {
         for (j = 0; j < nj - 1; j++) {

            fscanf(f, "%f", &temp1);
            f_xyz[i][j][k] = temp1;
         }
         fscanf(f, "%f\n", &temp1);
         f_xyz[i][nj - 1][k] = temp1; // j=  MachArray => colomn
      } // ni= AlfaArray =>row
      // k = reinolds Array
   }

   if (fclose(f) == EOF)
      return -1;

   *nx = ni;
   *ny = nj;
   *nz = nk;
   fclose(f);
   return 0;
}

int ReadFile3Dcwf(char *filename, float ax[7], float ay[10], float az[9],
    float f_xyz[7][10][9], int *nx, int *ny, int *nz) {

   FILE *f;
   int i, j, k, ni, nj, nk;
   float temp1;
   char s[30];
   if ((f = fopen(filename, "r")) == NULL) {
      clrscr();
      printf("\nfile %s Not Found\n", filename);
      getch();
      return -1;
   }
   fscanf(f, "%d %d %d\n", &ni, &nj, &nk);
   f_xyz[0][0][0] = 0.;
   for (i = 0; i < ni - 1; i++) {
      fscanf(f, "%f", &temp1);
      ax[i] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ax[ni - 1] = temp1;

   for (j = 0; j < nj - 1; j++) {
      fscanf(f, "%f", &temp1);
      ay[j] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   ay[nj - 1] = temp1;

   for (k = 0; k < nk - 1; k++) {
      fscanf(f, "%f", &temp1);
      az[k] = temp1;
   }
   fscanf(f, "%f\n", &temp1);
   az[nk - 1] = temp1;

   for (k = 0; k < nk; k++) {
      fscanf(f, "%s", s);
      for (i = 0; i < ni; i++) {
         for (j = 0; j < nj - 1; j++) {

            fscanf(f, "%f", &temp1);
            f_xyz[i][j][k] = temp1;
         }
         fscanf(f, "%f\n", &temp1);
         f_xyz[i][nj - 1][k] = temp1; // j=  MachArray => colomn
      } // ni= AlfaArray =>row
      // k = reinolds Array
   }

   if (fclose(f) == EOF)
      return -1;

   *nx = ni;
   *ny = nj;
   *nz = nk;
   fclose(f);
   return 0;
}

int ReadFile3D_7x12x5 (char *filename,float ax [7],float ay [12],float az [5]
		,float f_xyz[7][12][5],int *nx,int *ny,int *nz)
{

	 FILE  *f ;
	 int   i, j, k, ni, nj, nk ;
	 float temp1 ;
	 char s[30];
	 if ((f = fopen (filename, "r")) == NULL){
		clrscr();
		printf("\nfile %s Not Found\n",filename);
		getch();
		return -1 ;
	 }
	 fscanf (f, "%d %d %d\n", &ni, &nj, &nk) ;
	 f_xyz [0][0][0] = 0. ;
	 for (i=0 ; i<ni-1 ; i++){
	fscanf (f, "%f", &temp1) ;
	ax [i] = temp1 ;
	 }
	 fscanf (f, "%f\n", &temp1) ;
	 ax [ni-1] = temp1 ;

	 for (j=0 ; j<nj-1 ; j++){
	fscanf (f, "%f", &temp1) ;
	ay [j] = temp1 ;
	 }
	 fscanf (f, "%f\n", &temp1) ;
	 ay [nj-1] = temp1 ;

	 for (k=0 ; k<nk-1 ; k++){
	fscanf (f, "%f", &temp1) ;
	az [k] = temp1 ;
	 }
	 fscanf (f, "%f\n", &temp1) ;
	 az [nk-1] = temp1 ;

	 for (k=0 ; k<nk ; k++){
	 fscanf(f,"%s",s);
	for (i=0 ; i<ni ; i++){
		 for (j=0 ; j<nj-1 ; j++){

		fscanf (f, "%f", &temp1) ;
		f_xyz [i][j][k] = temp1 ;
		 }
		 fscanf (f, "%f\n", &temp1) ;
		 f_xyz [i][nj-1][k] = temp1 ;  // j=  MachArray => colomn
	}                                      // ni= AlfaArray =>row
						   // k = reinolds Array
	 }

	 if (fclose (f) == EOF) return -1 ;

	 *nx = ni ;
	 *ny = nj ;
	 *nz = nk ;
	 fclose(f);
	 return 0 ;
}
