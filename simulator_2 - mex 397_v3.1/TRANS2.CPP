// In The Name Of God;
#include"stdafx.h"
#include "m273n.h"
extern double d_j,t_burn;
double tburn=45.37;
float cmalfa_t[9][12],cnalfa_t[9][12],cmdelt_t[9][12],cndelt_t[9][12],clldela_[6][13];
float cmalfaw_[9][10],cnalfaw_[9][10],cmdeltaw_[9][10],cndeltaw_[9][10],clldelaw_[9][10];

float difdat(float mx1[][12],float mx2[][12]);
float difdat1(float mx1[][13],float mx2[][13]);
float difdatw(float mx1[][10],float mx2[][10]);
float difdatw1(float mx1[][10],float mx2[][10]);
float interpol1(float m,float a,float mx[6][13]);
float interpolWt(float m,float a,float mx[9][10]);
float interpol2(float m,float a,float mx[9][12]);


void Transe2(void)
{
  FILE  *in, *out1, *out2, *out3, *jdvl1, *jdvl2;
  const float pi = 3.141592654;
//  char temp[13];
//  char chr[256];
//  float zarib[3], value;
  int i=0,j=0,flg2=1;
//  char ch;
  float r2d, d2r ,niru,def,Hm;
  float t,It,m,ix,iy,T,xcg,xbc,alfa,cza,czq,czdele,cma,cmad,d,s,
	cmq,cmdele,cldela,_cma[9][12],_cna[9][12],_cmde[9][12],_cnde[9][12],clldela[6][12],
	_clda[6][13],clda,clp,cx,theta,mach,h,u,row,q,teta,dele,cw,qq,stg,
	ar10,ar11, ar12,ar13,a1,a2,a3,a4,a5,a6,a7,a8,xcp,
	_cmaw[9][10],_cnaw[9][10],_cmdew[9][10],_cndew[9][10],_cldaw[9][10];
  float A2,A1,A0,B1,B0,
	C2,C1,C0,D2,D1,D0,E3,E2,E1,E0,
	num_phis1,
	den_phis3, den_phis2, den_phis1;
  if((in=fopen("input_tf.dat", "rt")) == NULL)        //Open input file 1
  {
    fprintf(stderr, "\nCannot open input_tf.DAT input file");
   // exit(0);
  }
  if((out1=fopen("APITCH.DAT", "wt")) == NULL)     // Open output file 1
  {                                                // In this file will write Coef. of
						 // Transfer function for Pitch
		fprintf(stderr, "\nCannot open APITCH.DAT output file");
   // exit(0);
  }


  if((out2=fopen("AROLL.DAT", "wt")) == NULL)      // Open output file 3
  {                                                // In this file will write Coef. of
						 // Transfer function for Roll
	fprintf(stderr, "\nCannot open AROLL.DAT output file");
   // exit(0);
  }

   fprintf(out1, "%% Niuta       B1.S + B0 \n");
   fprintf(out1, "% -----=----------------------------------;   \n");
   fprintf(out1, "% DelE   S^3 + A2.S^2 + A1.S + A0\n");
   fprintf(out1, "%% Teta   C2.S^2 + C1.S + C0 \n");
   fprintf(out1, "% -----=----------------------------------;   \n");
   fprintf(out1, "% DelE   S^3 + A2.S^2 + A1.S + A0\n");
   fprintf(out1, "% Alpha   D2.S^2 + D1.S + D0 \n");
	 fprintf(out1, "% -----=----------------------------------;   \n");
   fprintf(out1, "% DelE   S^3 + A2.S^2 + A1.S + A0\n");
   fprintf(out1, "% Acy    E3.S^3 + E2.S^2 +E1.S+ E0\n");
   fprintf(out1, "% -----=----------------------------------;   \n");
	fprintf(out1, "% DelE   S^3 + A2.S^2 + A1.S + A0\n");

   fprintf(out1, "%%  time  Qbar        Mach    Theta(rad) 	A2        A1        A0        B1       B0         C2         C1       C0        D2        D1        D0        E3        E2        E1         E0	    Hm     stage		\n");

   fprintf(out2, "%  Phi                num0  \n");
   fprintf(out2, "% -----=-----------------------------------;   \n");
   fprintf(out2, "% DelA  den2.S^2 + den1.S + den0\n");
   fprintf(out2, "%%   time  Qbar      Speed     num0       den2        den1        den0	qq     stage	\n");

// first line of output data

  r2d = 180 / pi;
  d2r = pi /180;
  double kc=1.;
  while (!feof(in))
	{
	fscanf(in, "%f", &t);             //Read information from input file 1
	fscanf(in, "%f", &u);             //Read information from input file 1
	fscanf(in, "%f", &q);             //Read information from input file 1
	fscanf(in, "%f", &m);             //Read information from input file 1
	fscanf(in, "%f", &xbc);           //Read information from input file 1
	fscanf(in, "%f", &ix);            //Read information from input file 1
	fscanf(in, "%f", &iy);            //Read information from input file 1
	fscanf(in, "%f", &T);             //Read information from input file 1
	fscanf(in, "%f", &alfa);          //Read information from input file 1
	fscanf(in, "%f", &dele);          //Read information from input file 1
	fscanf(in, "%f", &dela);          //Read information from input file 1
	fscanf(in, "%f", &teta);          //Read information from input file 1
	fscanf(in, "%f", &mach);          //Read information from input file 1
	fscanf(in, "%f", &czq);           //Read information from input file 1
	fscanf(in, "%f", &cmq);           //Read information from input file 1
	fscanf(in, "%f", &clp);           //Read information from input file 1
	fscanf(in, "%f", &cx);
	fscanf(in, "%f", &qq);
//	fscanf(in, "%f", &Hm);
      	fscanf(in, "%f", &stg);
//Read information from input file 1
//-----------------------------------------------
//	T=cx=0.;
      //  t_burn=12.37,d_j=12.;


	if(t>tburn+d_j)
	{
	s=d=0.1;
	}
	else
	{
	d=0.76;
	s=0.4534;
	}



	//d=0.76;//0.457;     //Refrence Length of Missile/
	//s = Aref=0.4534;//0.164;
	dele=dela=1.;
	alfa=fabs(alfa);
	xbc=fabs(xbc);

//-------------------------------------------------------
if (flg2==1)
{

	jdvl1=fopen("tr1300.dat","r");
	fscanf(jdvl1,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<12;j++) fscanf(jdvl1,"%f",&cmalfa_t[i][j]);
	fscanf(jdvl1,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<12;j++) fscanf(jdvl1,"%f",&cnalfa_t[i][j]);
	fscanf(jdvl1,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<12;j++) fscanf(jdvl1,"%f",&cmdelt_t[i][j]);
	fscanf(jdvl1,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<12;j++) fscanf(jdvl1,"%f",&cndelt_t[i][j]);
	fscanf(jdvl1,"%s",s);
	for(i=0;i<6;i++) for(j=0;j<13;j++) fscanf(jdvl1,"%f",&clldela_[i][j]);
	fclose(jdvl1);


	difdat(_cma,cmalfa_t);
	difdat(_cna,cnalfa_t);
	difdat(_cmde,cmdelt_t);
	difdat(_cnde,cndelt_t);
	difdat1(_clda,clldela_);

	jdvl2=fopen("tr1300w.dat","r");
	fscanf(jdvl2,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<10;j++) fscanf(jdvl2,"%f",&cmalfaw_[i][j]);
	fscanf(jdvl2,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<10;j++) fscanf(jdvl2,"%f",&cnalfaw_[i][j]);
	fscanf(jdvl2,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<10;j++) fscanf(jdvl2,"%f",&cmdeltaw_[i][j]);
	fscanf(jdvl2,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<10;j++) fscanf(jdvl2,"%f",&cndeltaw_[i][j]);
	fscanf(jdvl2,"%s",s);
	for(i=0;i<9;i++) for(j=0;j<10;j++) fscanf(jdvl2,"%f",&clldelaw_[i][j]);
	fclose(jdvl2);

	difdatw1(_cmaw,cmalfaw_);
	difdatw1(_cnaw,cnalfaw_);
	difdatw1(_cmdew,cmdeltaw_);
	difdatw1(_cndew,cndeltaw_);
	difdatw1(_cldaw,clldelaw_);
	flg2=0;
  }

if(t<tburn+d_j)
{
 czdele=interpol2(mach,dele,_cnde)*r2d;
 cmdele=interpol2(mach,dele,_cmde)*r2d+czdele*xbc/d;
 cza=interpol2(mach,alfa,_cna)*r2d;
 cma=interpol2(mach,alfa,_cma)*r2d+cza*xbc/d;
 cldela=fabs(interpol1(mach,dela,_clda))*r2d;
 }
 else
{
 czdele=-interpolWt(mach,dele,_cndew)*r2d;
 cmdele=-interpolWt(mach,dele,_cmdew)*r2d+czdele*xbc/d;
 cza=interpolWt(mach,alfa,_cnaw)*r2d;
 cma=interpolWt(mach,alfa,_cmaw)*r2d+cza*xbc/d;
 cldela=fabs(interpolWt(mach,dela,_cldaw))*r2d;
 }

 czq=fabs(czq)*r2d;
 cmq=cmq*r2d+czq*xbc/d;
 clp=clp*r2d;
 cx=fabs(cx);
 cmad=0.;
//**********
//	C1 = (-a2*a7+a3*a6)*kc;                  // ------- = ----------------------------
 a1 =(T+q*s*(cza-cx))/(m*u);
 a2=q*s*czdele/(m*u);
 a3=q*s*d*czq/(2.*m*u*u);
 a4=0.*9.81*sin(teta)/u;//*cos(45.*d2r)/u;
 a5=q*s*d*cma/iy;
 a6=q*s*d*cmdele/iy;
 a7=q*s*d*d*cmq/(2*u*iy);
 ar10 = cldela;
 ar11 = ix/(s*q*d);
 ar12 = -d*clp/(2*u);
 ar13 = 0.;
 //Transfer Function of pitch

	A2 =a1-a4-a7;
	A1 =-a1*a7+a4*a7-a5+a3*a5;
	A0 =a4*a5;
//coefficient kc convert Zb to Zc
			   //pitch angle        // Nuta(S)          B1*S  + B0
	B1 =a6*kc;                              // -------- = ----------------------------
	B0 =(-a2*a5+a1*a6-a4*a6)*kc;            // Dele(S)     S^3 + A2*S^2 + A1*S + A0

	C2 =a2*kc;   //flight path angle         // Teta(S)         C2*S^2 + C1*S + C0
	C1 = (-a2*a7+a3*a6)*kc;                  // ------- = ----------------------------
	C0 =(-a2*a5+a1*a6)*kc;                   // Dele(S)    S^3 + A2*S^2 + A1*S + A0

	D2 = -a2*kc;                         // alfa(S)         D2*S^2 + D1*S + D0
	D1 =(a2*a7+a6-a3*a6)*kc;             // ------- = ----------------------------
	D0 =(-a4*a6)*kc;                     // Dele(S)    S^3 + A2*S^2 + A1*S + A0

	E3 =u*C2; //u*B1;
	E2 =u*C1; //u*B0;	                 // acz(S)  E3*S^3 + E2*S^2 + E1*S  + E0
	E1 =u*C0; //0.;	                         // ----- = -------------------------------------
	E0 =0.;					//  Dele(S)     S^3 + A2*S^2 + A1*S + A0
// Transfer Function of Roll
	num_phis1 = ar10;
	den_phis3 = ar11;            // Phi(S)         ar10
	den_phis2 = ar12;            // ------- = --------------
	den_phis1 = ar13;            // Dela(S)    ar11*S^2 + ar12*S
	if(stg==6)
	A1=A1;

// def=1.*9.81*A1/E1*r2d;
// if(def>20.) def=20.;
//niru=czdele*d2r*q*Aref*def;
    fprintf(out1, "%7.1f",t);
    fprintf(out1, "%10.2e",q);
    fprintf(out1, "%10.2e",mach);
    fprintf(out1, "%10.2e",alfa);
    fprintf(out1, "%10.2e",A2);
    fprintf(out1, "%10.2e",A1);
    fprintf(out1, "%10.2e",A0);
    fprintf(out1, "%10.2e",B1);
    fprintf(out1, "%10.2e",B0);
    fprintf(out1, "%10.2e",C2);
    fprintf(out1, "%10.2e",C1);
    fprintf(out1, "%10.2e",C0);
    fprintf(out1, "%10.2e",D2);
    fprintf(out1, "%10.2e",D1);
    fprintf(out1, "%10.2e",D0);
    fprintf(out1, "%10.2e",E3);
    fprintf(out1, "%10.2e",E2);
    fprintf(out1, "%10.2e",E1);
    fprintf(out1, "%10.2e",E0);
    fprintf(out1, "%10.2e",qq);
    fprintf(out1, "%10.2e\n",stg);

    fprintf(out2, "%7.1f ",t);
    fprintf(out2, "%12.2e ",q);
    fprintf(out2, "%12.4e",u);
    fprintf(out2, "%12.4e",num_phis1);
    fprintf(out2, "%12.4e",den_phis3);
    fprintf(out2, "%12.4e",den_phis2);
    fprintf(out2, "%12.4e",den_phis1);
    fprintf(out2, "%12.4e",qq);
    fprintf(out2, "%12.4e\n",stg);

  }
  fclose(in);
  fclose(out1);
  fclose(out2);
}
//_________________________________________________________________
float difdat(float mx1[][12],float mx2[][12])
{
 int i,j;
  for(i=0;i<9;i++)
	  {
	  for(j=0;j<12;j++)
		 {
			if(i<8)
			 {
				mx1[i][j]=mx2[i?i+1:2][j]-mx2[(i?i:1)-1][j];
				mx1[i][j]=mx1[i][j]/4.;
			 }
			else
				mx1[i][j]=mx1[i-1][j];
		  }

	  }
	  return(mx1[9][12]);
}
float difdat1(float mx1[][13],float mx2[][13])
{
 int i,j;
  for(i=0;i<6;i++)
	  {
	  for(j=0;j<13;j++)
		 {
			if(i<5)
			 {
				mx1[i][j]=mx2[i?i+1:2][j]-mx2[(i?i:1)-1][j];
				mx1[i][j]=mx1[i][j]/4.;
			  }
			else
				mx1[i][j]=mx1[i-1][j];
		  }

	  }
	  return(mx1[6][13]);
}

float difdatw(float mx1[][10],float mx2[][10])
{
 int i,j;
  for(i=0;i<6;i++)
	  {
	  for(j=0;j<10;j++)
		 {
			if(i<5)
			 {
			 mx1[i][j]=mx2[i?i+1:2][j]-mx2[(i?i:1)-1][j];
			 mx1[i][j]=mx1[i][j]/4.;
			 }
			else mx1[i][j]=mx1[i-1][j];
		  }

	  }
	  return(mx1[6][10]);
}


float difdatw1(float mx1[][10],float mx2[][10])
{
 int i,j;
  for(i=0;i<9;i++)
	  {
	  for(j=0;j<10;j++)
		 {
			if(i<8)
			 {
			 mx1[i][j]=mx2[i?i+1:2][j]-mx2[(i?i:1)-1][j];
			 mx1[i][j]=mx1[i][j]/4.;
			 }
			else mx1[i][j]=mx1[i-1][j];
		  }

	  }
	  return(mx1[9][10]);
}

float difdatw11(float mx1[][9],float mx2[][9])
{
 int i,j;
  for(i=0;i<9;i++)
	  {
	  for(j=0;j<9;j++)
		 {
			if(i<8)
			 {
			 mx1[i][j]=mx2[i?i+1:2][j]-mx2[(i?i:1)-1][j];
			 mx1[i][j]=mx1[i][j]/4.;
			 }
			else mx1[i][j]=mx1[i-1][j];
		  }

	  }
	  return(mx1[9][9]);
}

float interpol2(float m,float a,float mx[9][12])
{
		float angle_t[9]={0.,2.,4.,6.,8.,10.,12.,14.,16.};
		float mach_t[12]={0.3,0.5,0.8,1.2,1.5,2.,5.,6.,7.,10.,11.,12.};


		int ma=9,mm=12,i,j;


		float c1,c2,c,S=0;
		S=(a>=0)?0:(a=-a);
		for(i=1;i<ma && a>angle_t[i] ;i++);i=(--i==ma-1)?ma-2:i;
		for(j=1;j<mm && m>mach_t[j] ;j++);j=(--j==mm-1)?mm-2:j;
		c1 =mx[i][j] + (mx[i][j+1]-mx[i][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c2 =mx[i+1][j] + (mx[i+1][j+1]-mx[i+1][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c  =c1 + (c2-c1)*(a-angle_t[i])/(angle_t[i+1]-angle_t[i]);
		return (S)?-c:c;
}
float interpolWt(float m,float a,float mx[9][10])
{
		float angle_t[9]={0.,2.,4.,6.,8.,10.,12.,14.,16.};
		float angle_d[9]={0.,2.,4.,6.,8.,10.,12.,14.,16.};
		float mach_t[10]={3.,4.,5.,6.,7.,8.,9.,10.,11.,12.};

		int ma=9,mm=10,i,j;
//if(m<3.) m=3.;
//if(m>12.) m=12.;
//		if(mx==cadeltaw||mx==cmdeltaw||mx==cndeltaw||mx==_cmdew||mx==_cndew||mx==_cldaw)
//		for(i=0;i<6;i++) angle_t[i]=angle_d[i];

		float c1,c2,c,S=0;
		S=(a>=0)?0:(a=-a);
		for(i=1;i<ma && a>angle_t[i] ;i++);i=(--i==ma-1)?ma-2:i;
		for(j=1;j<mm && m>mach_t[j] ;j++);j=(--j==mm-1)?mm-2:j;
		c1 =mx[i][j] + (mx[i][j+1]-mx[i][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c2 =mx[i+1][j] + (mx[i+1][j+1]-mx[i+1][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c  =c1 + (c2-c1)*(a-angle_t[i])/(angle_t[i+1]-angle_t[i]);
		return (S)?-c:c;
}


float interpol1(float m,float a,float mx[6][13])
{
		float angle_t[6]={0.,2.,4.,6.,8.,10.};
		float mach_t[13]={0.5,0.8,1.2,1.5,2.,3.,5.,6.,7.,8.,10.,11.,12.};
		int ma=6,mm=13,i,j;

	 //	if(mx==cadelta0||mx==cmdelta0||mx==cndelta0)
	 //	for(i=0;i<6;i++) angle_t[i]=angle_d[i];

		float c1,c2,c,S=0;
		S=(a>=0)?0:(a=-a);
		for(i=1;i<ma && a>angle_t[i] ;i++);i=(--i==ma-1)?ma-2:i;
		for(j=1;j<mm && m>mach_t[j] ;j++);j=(--j==mm-1)?mm-2:j;
		c1 =mx[i][j] + (mx[i][j+1]-mx[i][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c2 =mx[i+1][j] + (mx[i+1][j+1]-mx[i+1][j]) * (m-mach_t[j]) / (mach_t[j+1]-mach_t[j]);
		c  =c1 + (c2-c1)*(a-angle_t[i])/(angle_t[i+1]-angle_t[i]);
		return (S)?-c:c;
}
