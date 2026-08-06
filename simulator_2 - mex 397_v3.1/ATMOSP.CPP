#include"stdafx.h"
#include"M273N.H"
//#include "M273N.H"
//#include <stdio.h>
#include <cstdio>
double ConstM[5],slipe,REarth,g0Lat,MoleculWeight,hight;
extern double temp,press,dens,d2r,ren,vm,hm;
double Rmu;
int n;
int table;
struct {
	float hb;
	float tb;
	float pb;
	}aero[158];
void Initat(int season,double lat,double hl,double temp0)
{
/*
 PURPOSE    To find the atmospheric table that must be used and to
	    compute some other necessary parameters used in the
	    'atmosp' subroutine.

 REMARKS    Defining the constansts
	    Season constants:    Summer  <======> Season=1
				 Spring/Fall <==> Season=2
				 Winter  <======> Season=3

 INPUTS     season, Alat


 OUTPUTS    Outputs are returned through the common block /Catmos/
	    Alti <======> Geometric altitude
	    a.hb(i) <=====> Base altitudes
	    a.tb(i) <=====> temperatures at base altitudes
	    a.pb(i) <=====> Presures at base altitudes
	    ConstM(i) <=> Coefficients of molecular weight polynomial
	    g0Lat <=====> Accelaration of gravity at surface level
			  at the specified latitude
	    REarth <====> Radius of earth at the specified latitude


 EXTERNALS  None

*/


//...Determining the atmospheric table that must be used
//...Calculating the coefficients of the molecular weight polynomial
switch (season)
{
	case 1:
	{
	  ConstM[0]=-9.1737e+2;
	  ConstM[1]=+3.5814e+1;
	  ConstM[2]=-5.0430e-1;
	  ConstM[3]=+3.1345e-3;
	  ConstM[4]=-7.2727e-6;
	if(lat<37.5*d2r)table=2;
	else if(lat<52.5*d2r)table=4;
	else  table=7;
	break;
	}
	case 2:
	  {
	  ConstM[0]=-8.6518e+2;
	  ConstM[1]=+3.3809e+1;
	  ConstM[2]=-4.7567e-1;
	  ConstM[3]=+2.9541e-3;
	  ConstM[4]=-6.8485e-6;
	  table=5;
	break;
	}
	case 3:
	  {
	  ConstM[0]=-8.1705e+2;
	  ConstM[1]=+3.1995e+1;
	  ConstM[2]=-4.5026e-1;
	  ConstM[3]=+2.7970e-3;
	  ConstM[4]=-6.4848e-6;
	 if(lat<37.5*d2r)table=1;
	  else if(lat<52.5*d2r)table=3;
	  else  table=6;
	break;
	}
}
if(lat<22.5*d2r)table=0;
FILE *atmf;
if(!(atmf=fopen("atmo.bin","rb")))
{
printf("\n File not found.(atmo.bin)");
//exit(255);
}
fseek(atmf,table*sizeof(aero),SEEK_SET);
//read(atmf->fd,&aero,sizeof(aero));
fread(&aero,sizeof(char),sizeof(aero),atmf);
fclose(atmf);
//...Changing the temp. profile with respect to surface temp.
 slipe = (aero[44].tb - temp0) / (aero[44].hb - hl);
 for(int i=0;i<45;i++)aero[i].tb= temp0 + slipe * (aero[i].hb - hl);

//...Calculating radius of earth and base acceleration of gravity
//   at latitude angle
double	aa =6378178.0;
double	bb =6356798.0;

	float slat=sin(lat);
	REarth=sqrt(1/(pow (cos(lat)/aa,2) + pow(slat/bb,2)));

	g0Lat=9.780327*(1+(0.005279+0.000023*slat*slat)*slat*slat);

}
/*
====================================================================
............................. ATMOS SUBROUTINE .....................
====================================================================*/
void atmosp(double Alti ,double *temp,double *press,double *dens,
	    double *sound_speed,double *Rmu)
{
/*
 PURPOSE    To compute density 'rho', temperature 'temp', viscosity
	    'Rmu', and pressure 'press' of the atmosphere at any
	    given altitude 'alti'.   The speed of sound 'c' at any
	    given altitude is also computed.

 USAGE      call atmosp(alti,rho,temp,Rmu,press,c)

 INPUTS     alti
	    And all through the common block /Catmos/

 OUTPUTS    temp <==> temperature of the atmospher
	    press <==> Pressure of the atmospher
	    dens <===> Density of the air
	    Rmu <===> Absolute viscosity
	    sound_speed <=====> Speed of sound

 EXTERNALS  None

*/

	static double  Rstar=8.31432e3;

//...Calculating the geopotential altitude
	if (Alti<0.0) Alti=0.0;
	if (Alti>116000.) Alti=116000.;
	hight=(g0Lat/9.80665)*(REarth*Alti/(REarth+Alti));

//...Calculating the index of the base layer, n
	if (hight<11000.)       n=(hight/250.);
	else if (hight<32000.)  n=(hight-11000.)/500.+44;
	else if (hight<90000.)  n=(hight-32000.)/1000.+86;
	else if (hight<116000.) n=(hight-90000.)/2000.+144;
	else	  n=156;
//...Calculating molecular weight
	if (Alti<90000.)	  MoleculWeight=28.9644;
	else for(int i=MoleculWeight=0;i<5;i++) MoleculWeight+=ConstM[i]*pow(Alti/1000,i);
//...Calculating temperature
	slipe=(aero[n+1].tb-aero[n].tb)/(aero[n+1].hb-aero[n].hb);
	*temp=aero[n].tb+slipe*(hight-aero[n].hb);
//...Calculating pressure
	if (fabs(slipe)>1.e-3)
	{
float	  Expo=g0Lat*MoleculWeight/(Rstar*slipe);
	  *press=aero[n].pb * pow(aero[n].tb/(*temp),(double)Expo);
	}
	else
	 *press=aero[n].pb* exp( -g0Lat*MoleculWeight*(hight-aero[n].hb)/(Rstar*aero[n].tb));

//...Calculating density, viscosity, and speed of sound
	*dens=MoleculWeight*(*press)/(Rstar*(*temp));
	*Rmu=1.458e-6*pow(*temp,1.5)/(*temp+110.4);
	*sound_speed=sqrt(1.4*Rstar*(*temp)/MoleculWeight);
//ren = ro.v.d/Rmu
if(*Rmu) ren=*dens*vm/(*Rmu);
}
