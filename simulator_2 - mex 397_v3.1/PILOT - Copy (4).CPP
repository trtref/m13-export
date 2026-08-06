

//-----------------
#include"stdafx.h"
#include "m273n.h"
#include "aplt.h"

#include "K_ACC9.h"

#include "K_ACC6.h"
#include "K_ACC61.h"

#include "K_ACC7.h"

#include "guidance.h"


#include "HGV_V01.H"
#include "HGV_V2.H"
#include "HGV_V3.H"
/*
#include "PSI_V03.H"

#include "PSI_V04.H"
#include "PSI_V05.H"//*/
#include "PSI_V51.H"
#include "PSI_V52.H"
#include "PSI_V6.H"
#include "PSI_V7.H"
#include "ACC_V8.H"
#include "ACC_V9.H"
/*
#include "qCond_V01.H"
#include "qCond_V02.H"
#include "qCond_V03.H"//*/
#include "qCond_V04.H"
//#include "qCond_V05.H"
//-------------------------
extern int ign2_cmd;
int const H_n = 11;//3.;//2.;//11;
int const q_n = 11;
int const M_n = 13;
double q_table[q_n] ={ 0.3,7.,14.,21.,28.,35.,42.,49.,56.,63.,70} ;
double H_table[H_n] ={ 0.0, 5000.0, 10000.0, 15000.0, 20000.0, 25000.0, 30000.0, 35000.0, 40000.0,45000.0, 50000.0 } ;
double Mach_table[M_n] = { 0.5, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.0 };
unsigned int NUM_H_Mach[2]= { H_n-1, M_n-1 };
int stride =H_n;
double look2_binlxpw(double _hm, double _Mach,double H_tab[],double Mach_tab[],
	float  table[],unsigned int NU_H_M[],unsigned int stride);
double gains_interpols(double x,int size,float  qMat[],float  gainsMat[]);
	
float interpol_MH(double m, double a, float mx[11][13]);
//-----------------------------
double finlim1;
int cmdFed;
void	SendFrame(unsigned int [],int);
//void SendFrame(unsigned int *,int);
//int  de2di(double t);

int SDmode1=0,SDmode2=0,SDmode3=0,SDmode4=0,SDmode5=0;

extern float vOut[6];
extern unsigned int Dig[6];
extern unsigned int Dig2[6];
extern mat3x1 Aff;
double delec0, delrc0;
double x1_old=0., z1_old=0., y1_old=0.;
double out_integ_pitch, out_integ_gama,integ_limit,out_integ_psi;  //sabzikar 90/5/4
double out_integ_roll, out_integ_yaw;
double out_integ_wz,out_integ_wy;
double du_comp_old,du_comp;

double Teta_sat,Teta_sat_033, Gama_sat,Psi_sat;
double Roll_sat, Acc_sat,delec_old;
double D_e1,D_a1;
double delex,delax,delrx,sat_err_a,sat_err_e,sat_err_r;
double K_p_integ_acc, K_i_integ_acc,K_p_integ_acc_p, K_i_integ_acc_p;
double K_p_integ_roll, K_i_integ_roll,K_p_integ_teta,K_p_integ_teta1,K_i_integ_teta;
double K_p_g, K_i_g,K_w_pitch,Ki_w_pitch,K_w_pitch1, K_w_yaw, K_w_roll, K_w_acc;

unsigned int t_state,t_stage;
int SelfDestructionMode=0;
double az_b, ay_b;
double q_old=0.,q_new = 0.,q_max=0.,q_max1=0,q_max2=0;
 int q_cunter=0,q_cunter1=0,q_cunter2=0,flg_q2=0;
extern double du_compensate1 , wy_acc_compensate;
double alfa_dot,dphi;
int pik_q=0,flg_q=0;
long  on_cntr=0;
/////////////////////////////////////////////////////////////////////////////
double K_w_pitch00,K_p_integ_teta00,K_i_integ_teta00,K_w_yaw00,K_i_integ_acc00;
double K_p_integ_acc00,K_w_roll00,K_p_integ_roll00,K_i_integ_roll00,t_q_p00;
double K_w_pitch11,K_i_integ_teta11,K_p_integ_teta11,K_w_yaw11,K_i_integ_acc11;
double K_p_integ_acc11,K_w_roll11,K_p_integ_roll11,K_i_integ_roll11,k_ramp;
double K_w_pitch22,K_i_integ_teta22,K_p_integ_teta22,K_p_integ_teta0,K_w_yaw22;
double K_i_integ_acc22,K_p_integ_acc22,K_w_roll22,K_p_integ_roll22,K_i_integ_roll22;
double t_q_p1,t_q_p0,K_w_pitch33,K_p_integ_teta2,K_i_integ_acc33,K_p_integ_acc33,K_w_roll33;
double K_p_integ_roll33,K_i_integ_roll33,t_q_p2,K_w_pitch2,K_w_roll44,K_p_integ_roll44;
double K_i_integ_roll44,K_w_pitch44,t_q_p3,t_q_p4,K_w_roll55,K_p_integ_roll55;
double K_i_integ_roll55,K_w_pitch55,t_q_p5,acc_sat;
double K_w_psi00,K_p_integ_psi00,K_i_integ_psi00;
double K_w_psi22,K_p_integ_psi22,K_i_integ_psi22;
double K_w_psi11,K_p_integ_psi11,K_i_integ_psi11;
//////////////////////////

double du_compensate1, du_compensate2, wx_compensate, wy_compensate,
    wz_compensate, wz_compensate1,wy_compensate1, wz_compensate2;
 double apc_limit,ayc_limit,VzRespP=0,IntgVzRespP=0,AbsVzRespP=0;
////////////
//1300C
extern double t_ctrl;
double mach330;
int oi_flg=0;
double out_integ_w_limit,du_pitch_limit,out_integ_limit,in_integ_pitch_limit,out_integ_yaw_limit;
//float k_w_acc2[11][13],ki_w_acc2[11][13],k_i_acc2[11][13];
int flag_alfa=0;
double out_integ_psi_limit,out_integ_wy_limit,in_integ_psi_limit,du_psi_limit;
double du_gama_lmt=0.2,out_integ_gama_lmt=0.4;
double K_w_psi,K_p_integ_psi,K_i_integ_psi;

/////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////
//   This routine calculates the dynamic pressure.
void DynPress()
{
  double      rhot2,rhot3,rhot1;
  double	  para1_1=1.450427886e-4 ;
  double	  para2_1=13.99548426;
  double	  para1_2=1.672038698e-4;
  double	  para2_2=13.90685586;
  double	  para1_3=2.2792106e-4;
  double	  para2_3=13.238985471+.003;

  if(Hme<4000)		rhot1=(para2_1+Hme*para1_1);
  else if(Hme<11.e3) 	rhot1=(para2_2+Hme*para1_2);
  else           	rhot1=(para2_3+Hme*para1_3);
  rhot2=floor(rhot1);
  rhot3=rhot1-rhot2;
  rhot3=pow(2,rhot3)*pow(2,rhot2);
// Find the dynamic pressure .
	q_new=Vm_t_2/rhot3;
  
   if (s_s > 5. && q_new < q_old)	q_cunter++;
   else								q_cunter = 0.;  
   
   if (s_s > 5. && q_new < q_old && flg_q)	q_cunter2++;
   else										q_cunter2 = 0.;

   if (q_cunter > 3. && flg_q == 0) 
   {
      flg_q = 1;
      q_max = q_new;
   }
   
   if (q_cunter2 > 3. && flg_q && flg_q2==0 ) 
   {
      flg_q2 = 1;
      q_max2 = q_new;
   }

   if (s_s < 3 && q_new < q_old)	q_cunter1++;
   else								q_cunter1 = 0.;

	if (100 < q_cunter1) q_cunter1 = 100;
	if (100 < q_cunter2) q_cunter2 = 100;
	if (100 < q_cunter) q_cunter = 100;

   if ( q_cunter1 > 5. && pik_q == 0)
   {
      pik_q = 1;
	  q_max1=q_new;
   }

   q_old = q_new;

   q = q_new;


}//End of DynPress

 void PilotGain(void) 
 {
   DynPress();


  if (q < 0.0001) q = 0.0001;
  
  if ((s_s < 2) && (q < 0.3)) q = 0.3;
  
  Teta_sat = 4.*(0.008 * q + 0.03) ;
  Roll_sat = 1.9896;
  if (q <15) Roll_sat = 3.*(0.035 * q + 0.1396) ;
  
  Acc_sat = q;
  ancomx_limit=25;
  //ancomx_limit=1.5*q;

      mach330 = Vm_t / 330.; // mach;//in oc mach isn't modeling
	 // hm = Hme;

   //aplt_step();

	out_integ_limit=0.35;
	out_integ_w_limit=q/40.;
	out_integ_yaw_limit=0.35;
	
	   //if (q > 220)				q = 220.;

	apc_limit = q / 2.;
	ayc_limit = q / 3.;
	if(hgv_flg==0)
	{   
		ayc_limit = q / 3.5;//1.8;
	}//
	else
	{
		ayc_limit = q / 3.;
		//ayc_limit = q / 10.;
		apc_limit = q / 3.;
	}

		
   // ******************************Gains**********************************
   // ----------------------------stage1 Gains-----------------------------

   if (s_s == 1 )//||s_s == 2) 
   {  
      if (pik_q == 0) 
	  {
         if (q < 10.) 
		 {
            K_w_pitch1 = 0.9 * 1.5 * 4. / (q + 1.);
            K_p_integ_teta1 = 10. / q;
            K_i_integ_teta = 40. / q;

            K_w_yaw = 1.5 * K_w_pitch1;
            K_i_integ_acc = 0.9 * 2.2 / q;
            K_p_integ_acc = 2. / q;

            K_w_roll = 1.8 * (0.015 * q + 1.024) / (q + 0.0);
            K_p_integ_roll = 0.9 * (0.0687 * q + 3.0) / (q + 0.0);
            K_i_integ_roll = 1.5 * (0.094 * q + 0.58) / (q + 0.0);

            K_w_roll00 = K_w_roll;
            K_p_integ_roll00 = K_p_integ_roll;
            K_i_integ_roll00 = K_i_integ_roll;

            K_w_yaw00 = K_w_yaw;
            K_i_integ_acc00 = K_i_integ_acc;
            K_p_integ_acc00 = K_p_integ_acc;

            K_w_pitch00 = K_w_pitch1;
            K_i_integ_teta00 = K_i_integ_teta;
            K_p_integ_teta00 = K_p_integ_teta1;

            t_q_p00 = t;
         }
         else 
		 {
            k_ramp = ramp(t_q_p00, t_q_p00 + 3.0, t, 1);

            K_w_pitch1 = K_w_pitch00 * (1. - k_ramp) +	k_ramp * 3. * 0.7 * 4. / (q);
            K_i_integ_teta = K_i_integ_teta00 * (1. - k_ramp) +	k_ramp * 40. / (q);
            K_p_integ_teta1 = K_p_integ_teta00 * (1. - k_ramp) + k_ramp * 20. / (q);

            K_w_yaw = K_w_yaw00 * (1. - k_ramp) + k_ramp * 3. * 0.7 * 4. / q;
            K_i_integ_acc = K_i_integ_acc00 * (1. - k_ramp) + k_ramp * 2.2 / q;
            K_p_integ_acc = K_p_integ_acc00 * (1. - k_ramp) + k_ramp * 2. / q;

            K_w_roll = K_w_roll00 * (1. - k_ramp) + k_ramp * 1.5 * (0.015 * q + 1.024) / (q + 0.0);
            K_p_integ_roll = K_p_integ_roll00 * (1. - k_ramp) + k_ramp * (0.0687 * q + 3.0) / (q + 0.0);
            K_i_integ_roll = K_i_integ_roll00 * (1. - k_ramp) + k_ramp * (0.094 * q + 0.58) / (q + 0.0);

			 if(q>50)
			 {
			 K_w_roll *= 0.5;
			 K_w_yaw *= 2;
			 }
            K_w_roll11 = K_w_roll;
            K_p_integ_roll11 = K_p_integ_roll;
            K_i_integ_roll11 = K_i_integ_roll;

            K_w_yaw11 = K_w_yaw;
            K_i_integ_acc11 = K_i_integ_acc;
            K_p_integ_acc11 = K_p_integ_acc;

            K_w_pitch11 = K_w_pitch1;
            K_i_integ_teta11 = K_i_integ_teta;
            K_p_integ_teta11 = K_p_integ_teta1;
            t_q_p0 = t;
            k_ramp = 0.;
         }
      }
      else 
	  {
         k_ramp = ramp(t_q_p0, t_q_p0 + 3.0, t, 1);

         K_w_pitch1 = K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
         K_i_integ_teta = K_i_integ_teta11 * (1. - k_ramp) + k_ramp * 85. / (q);
         K_p_integ_teta1 = K_p_integ_teta11 * (1. - k_ramp) + k_ramp * 4. * 7. / (q);

         K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / q;
         K_i_integ_acc = K_i_integ_acc11 * (1. - k_ramp) + k_ramp * 1.1 / q;
         K_p_integ_acc = K_p_integ_acc11 * (1. - k_ramp) + k_ramp * 2.4 / q;
		 if(q>50)	K_w_yaw = 0.*K_w_yaw11 * (1. - k_ramp) + 1 * 2.5 * 25. / q;
		 
		//v24
         K_w_roll = K_w_roll11 * (1. - k_ramp) + k_ramp * 0.7 * (0.015 * q + 1.024) / (q + 0.0);
         K_p_integ_roll = K_p_integ_roll11 * (1. - k_ramp) + k_ramp * (0.0687 * q + 3.0) / (q + 0.0);
         K_i_integ_roll = K_i_integ_roll11 * (1. - k_ramp) + k_ramp * (0.094 * q + 0.58) / (q + 0.0);

		 K_w_roll = K_w_roll11 * (1. - k_ramp) + k_ramp * 0.37 * (0.015 * q + 1.024) / (q + 0.0);
		 if (q>55)	K_w_roll =  0.8*0.7 * (0.015 * q + 1.024) / (q + 0.0);
		


		 K_w_roll22 = K_w_roll;
         K_p_integ_roll22 = K_p_integ_roll;
         K_i_integ_roll22 = K_i_integ_roll;

         K_w_yaw22 = K_w_yaw;
         K_i_integ_acc22 = K_i_integ_acc;
         K_p_integ_acc22 = K_p_integ_acc;

         K_w_pitch22 = K_w_pitch1;
         K_i_integ_teta22 = K_i_integ_teta;
         K_p_integ_teta22 = K_p_integ_teta1;
         t_q_p1 = t;
         k_ramp = 0.;


      }
   }
   else if (s_s == 2) 
   {
		out_integ_w_limit=2.918*q / 10.;
		du_pitch_limit= 5.*(.03 + 0.008 * q);
		out_integ_limit=0.4;
		in_integ_pitch_limit=4. * (.03 + 0.008 * q);//*/
//----------------
		k_ramp = ramp(t_q_p1, t_q_p1 + 1., t, 1);
		
		K_p_integ_roll =  0.569939*k_ramp*1.5* .2 / q;//0.3 / q;
		K_i_integ_roll = 0.000010*k_ramp*0.015 / q;//0.3 / q;
		K_w_roll = 0.794035*k_ramp*0.5 / q;

		//---------------------
		if (q>2.5)    
		{
         K_w_pitch1 =  1.876*k_ramp*2. / (q + 1.);
         K_p_integ_teta1 =   0.655*k_ramp*3. / (q + 0.1);
         K_i_integ_teta =   3.26*k_ramp*5. / (q + 0.1);
		}
		  else
		{
         K_w_pitch1 =  1.726*k_ramp*2. / (q + 1.);
         K_p_integ_teta1 =   0.78*k_ramp*3. / (q + 0.1);
         K_i_integ_teta =  5.2*k_ramp*5. / (q + 0.1);
		}

		du_pitch_limit=0.599467*3.6033*8.* (.03 + 0.008 * q);

/////////////////////	ocv14	
		if(q<1.)
		{
			K_w_pitch1 =  1.0*1.7*k_ramp*2. / (q + 1.);//1.5
			K_p_integ_teta1 =   0.5*k_ramp*3. / (q + 0.1);
			K_i_integ_teta =  0.5*k_ramp*5. / (q + 0.1);

			K_w_yaw = 1.101100*k_ramp*1.5 * K_w_pitch1;
			K_i_integ_acc = 0.000010*k_ramp*1.3*0.5 / q;
			K_p_integ_acc = 0.066212*k_ramp*0.15 / q;//

			du_pitch_limit= (.03 + 0.008 * q);
		}
		else
		{
			K_w_yaw = 1.5 * K_w_pitch1;
			K_i_integ_acc = 1*0.5 / q;
			K_p_integ_acc = 0.15 / q;
		}

//------------------------------//v23
//--------------------------
		out_integ_wy_limit = 0.25;
		du_psi_limit=Psi_sat ;
		in_integ_psi_limit=Psi_sat ;//* 0.033;
		out_integ_psi_limit=0.15;
		
		k_ramp=1;
		if (q<3.||q>15)
		{
			k_ramp = ramp(t_q_p1, t_q_p1 + 3., t, 1);
			K_w_psi = K_w_pitch1;//
			//K_w_psi =1.*k_ramp*gains_interpols(q,qSize6,qMat6,Kw_psi6);
			K_p_integ_psi = k_ramp*gains_interpols(q,qSize6,qMat6,Kp_psi6);
			K_i_integ_psi = k_ramp*gains_interpols(q,qSize6,qMat6,Ki_psi6);//
			
		}
		else //if(q<15)
		{
			K_w_psi = k_ramp*gains_interpols(q,qSize52,qMat52,Kw_psi52);
			K_p_integ_psi = k_ramp*gains_interpols(q,qSize52,qMat52,Kp_psi52);
			K_i_integ_psi = k_ramp*gains_interpols(q,qSize52,qMat52,Ki_psi52);
		}

		//k_ramp = 1;//ramp(t_q_p1, t_q_p1 + 3., t, 1);
		K_w_psi *=1.*gains_interpols(q,qSize7,qMat7,Kw_psi7);
		K_p_integ_psi *= 1*gains_interpols(q,qSize7,qMat7,Kp_psi7);
		K_i_integ_psi *= 1*gains_interpols(q,qSize7,qMat7,Ki_psi7);

		K_i_integ_psi *=0.45;

		k_ramp = 1;//ramp(t_q_p1, t_q_p1 + 2., t, 1);
		K_w_pitch1=k_ramp*K_w_psi;
		K_p_integ_teta1=k_ramp*K_p_integ_psi;
		K_i_integ_teta=k_ramp*0.75*K_i_integ_psi;//*/
//--------------
	  if(q<30)
	  { 
		K_w_yaw =  1.5*3.45 / (q + 1.);
		K_w_yaw =  1.5*2.45 / (q + .1);
		K_i_integ_acc = (2.5 / q);
		K_p_integ_acc = 0.3 / q;//*/
	  }
	  else
	  {
		K_w_yaw = 1*gains_interpols(q,qSize8,qMat8,Kw_acc8);
		K_i_integ_acc = 1*gains_interpols(q,qSize8,qMat8,Ki_acc8);
		K_p_integ_acc = 1*gains_interpols(q,qSize8,qMat8,Kp_acc8);
			
	  }//*/

	if(q<2.5)
	{
	K_w_roll = 0.6 / (q + 1.0);
	K_p_integ_roll = 0.4 / (q + 1.0);
	//K_i_integ_roll = 0.4 / (q + 1.0);//*/
	}
	  
      t_q_p2 = t;
      k_ramp = 0.0;
      K_p_integ_acc33 = K_p_integ_acc;
      K_i_integ_acc33 = K_i_integ_acc;
      K_p_integ_roll33 = K_p_integ_roll;
      K_i_integ_roll33 = K_i_integ_roll;
      K_w_pitch33 = K_w_pitch1;
      K_w_roll33 = K_w_roll;//*/
//---------------
 if (gamac_flg)
 {
	 {
      k_ramp = ramp(t_q_p1, t_q_p1 + 3.0, t, 1);

      K_w_pitch2 = K_w_pitch22 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);// 12. / q / 30.;
      K_i_integ_teta = 0. * K_i_integ_teta22 * (1. - k_ramp) +k_ramp * 85. / (q); // 85. / q / 30.;
      K_p_integ_teta2 = K_p_integ_teta22 * (1. - k_ramp) +k_ramp * 4. * 7. / (q); // 0.9 * 20. /(10 + q) / 30.;

      K_w_yaw = K_w_yaw22 * (1. - k_ramp) + k_ramp * 1.5 * 25. / q;// 12 / q / 30.;// K_w_pitch1;
      K_i_integ_acc = K_i_integ_acc22 * (1. - k_ramp) + k_ramp * 1.1 / q;// 1.1 / q / 30.;
      K_p_integ_acc = K_p_integ_acc22 * (1. - k_ramp) + k_ramp * 2.4 / q;// 0.8 * 2. / q / 30.;

      K_w_roll = K_w_roll22 * (1. - k_ramp) + k_ramp * 0.5 * 0.9 / (q);
      K_p_integ_roll = K_p_integ_roll22 * (1. - k_ramp) +k_ramp * 0.5 * 0.8 * 1. / (q);
      K_i_integ_roll = K_i_integ_roll22 * (1. - k_ramp) + k_ramp * 0.3 / q;

      // 1402/11/30 baraye zaman motor vahab2
      // if (q < 0.1) {
      // K_p_integ_roll = K_i_integ_roll = 0.;
      // K_w_roll *= 0.5;
      // }

      if (K_p_integ_teta2 > 50.)K_p_integ_teta2 = 50.;

      K_i_g = 1. * 1.2 * .5 / q;
      K_p_g = 0.1 * ((400. / q) + 50.);

      if (K_p_g > 300.)K_p_g = 300.;

      K_w_roll33 = K_w_roll;
      K_p_integ_roll33 = K_p_integ_roll;
      K_i_integ_roll33 = K_i_integ_roll;
      K_w_pitch33 = K_w_pitch2;
      K_i_integ_acc33 = K_i_integ_acc;
      K_p_integ_acc33 = K_p_integ_acc;

      t_q_p2 = t;
      k_ramp = 0.;
   }
 }
//--------------------------
   }
   else if (s_s == 3.) 
   {
	   	k_ramp = ramp(t_q_p2, t_q_p2 + 1.0, t, 1);

//------------------------1300b
	 
	K_w_roll = K_w_roll33 * (1. - k_ramp) + k_ramp * 0.1 / (q + 0.01);
	K_p_integ_roll = K_p_integ_roll33 * (1. - k_ramp) +k_ramp * 0.2 * 0.9 * 0.5 / (q + .1);
	K_i_integ_roll = K_i_integ_roll33 * (1. - k_ramp) + k_ramp * 2.2 * 0.25 /(q + 3.);

	if (gamac_flg) 
	{
		K_w_pitch = 0. * K_w_pitch33 * (1. - k_ramp) + k_ramp * .5 / (q);
		K_p_integ_acc = 0.3 / q;
	}
	else
	{
		K_w_pitch = 1.0*(1.0 - k_ramp) * K_w_pitch33 +(k_ramp * 1.5 * 0.2) / q ;//ocv14
		K_p_integ_acc = 0.0;
	}
	
    if (30.0 < K_w_pitch) K_w_pitch = 30.0;
    
    K_i_integ_acc = 0.0;
    //K_p_integ_acc = 0.0;
	 //K_p_integ_acc =  k_ramp *0.13 / q;

    K_w_yaw = K_w_pitch;

	//----------
 //-----------------------------------
      K_w_roll44 = K_w_roll;
      K_p_integ_roll44 = K_p_integ_roll;
      K_i_integ_roll44 = K_i_integ_roll;
      K_w_pitch44 = K_w_pitch;

      t_q_p3 = t;
      k_ramp = 0.;//*/
   }
   else if (s_s == 4) 
   {
      k_ramp = ramp(t_q_p2, t_q_p3 + 5.0, t, 1);
      K_w_roll = K_w_roll44 * (1. - k_ramp) + k_ramp * 0.;
      K_p_integ_roll = 0. * K_p_integ_roll44 * (1. - k_ramp) + k_ramp * 0.;
      K_i_integ_roll = 0. * K_i_integ_roll44 * (1. - k_ramp) + k_ramp * 0.;
      K_w_pitch = K_w_pitch44 * (1. - k_ramp) + k_ramp * 0.;

      K_p_integ_acc = 0. * 0.02;
      K_i_integ_acc = 0. * 1. / (q + 0.1);
      K_w_pitch = 0. * 4. / (q + 0.1);
      out_integ_pitch = 0.0;
      out_integ_yaw = 0.0;
      out_integ_roll = 0.;

      K_w_yaw = K_w_pitch;

      t_q_p4 = t;
      k_ramp = 0.;
   }
   else if (s_s == 5.) 
   {
	   
      k_ramp = ramp(t_q_p4, t_q_p4 + 3.0, t, 1);

      K_w_roll = 0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1);
      K_p_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1);
      K_i_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.15 / (q + 0.1);

      K_w_pitch = 0. * (1. - k_ramp) + k_ramp * .4 / (q);
      if (K_w_pitch > 30.)	K_w_pitch = 30.;

      K_i_integ_acc = 0.;
      K_p_integ_acc = 0.;

      K_w_yaw = K_w_pitch;
	  //---------------
      K_w_roll55 = K_w_roll;
      K_p_integ_roll55 = K_p_integ_roll;
      K_i_integ_roll55 = K_i_integ_roll;
      K_w_pitch55 = K_w_pitch;

      t_q_p5 = t;
      k_ramp = 0.;//*/


   }
//-----------------------s_s 6 Gains---------------------
   else if (s_s == 6.) 
   {
	//----------------- org
	k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);

	out_integ_limit=0.35;
	out_integ_w_limit=q/40.;
	du_pitch_limit=2. * q;//
	K_p_integ_acc = 0.;
	//--------------------------------------

	if (flg_q == 1) 
	{
		K_w_roll = 0.301562*0.216/ q;
		K_p_integ_roll =0.864415*0.216/ q;
		if (q< 270) K_p_integ_roll = 0.254123*0.5 / q; 
		K_i_integ_roll = 0.207115*0.26 / q;//
	}
	else
	{
		K_w_roll = 0.372873*0.428 / q;
		K_p_integ_roll = 0.207368*2.7 / q;
		if (q< 134)     K_i_integ_roll = 0.877038*0.26 / q;
		else  K_i_integ_roll = 1.699113*0.8282 / q;
	}//

//============================  HGV =======================
	if(hgv_flg)//&& flg_q)//)
	{
		double PsoVar[]=  { 0.978822, 0.685671, 0.042410, 1.665596, 0.926071, 1.187857, 0.381027, 0.460290, 1.529987, 0.839202, 0.026803, 1.132884, };
		k_ramp = 1;//ramp(t_q_p5,t_q_p5 + 2.0,t,1);

		if (q<35)
		{
			K_w_pitch= PsoVar[0]*k_ramp*0.8368/(q);
			K_i_integ_acc=PsoVar[1]*k_ramp*1.5715/(q+32.);
			K_p_integ_acc=PsoVar[2]*k_ramp*0.01488/(q*q+11.08*q-2.067);//
			K_w_yaw =PsoVar[3]*k_ramp*0.66185*K_w_pitch;//
			if (q<12)   K_i_integ_acc=1.*PsoVar[4]*k_ramp*3.715/(q+32.);//1.57
			else  K_i_integ_acc=PsoVar[5]*k_ramp*2.15715/(q+32.);
		}
		else
		{
			K_w_pitch= PsoVar[6]*k_ramp*2.937/(q);
			K_i_integ_acc=PsoVar[7]*k_ramp*0.28654/(q+32.);
			K_p_integ_acc=0.;
			K_w_yaw =PsoVar[8]*k_ramp*0.7405*K_w_pitch; 
		}//
	//-------------------

		k_ramp = 1;
		K_w_pitch = k_ramp*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kwp_hgv1,NUM_H_Mach,stride);//
		K_i_integ_acc = k_ramp*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kia_hgv1,NUM_H_Mach,stride);//
		K_p_integ_acc=0.;
		Ki_w_pitch=0;
		K_w_yaw = K_w_pitch;//*/
		/*
			if (q<10)   K_i_integ_acc *=1.5;
			else  K_i_integ_acc *=0.8;//

			if (q>10)   K_w_yaw *=1.5;
			else  K_w_yaw *=0.8;//*/
	//-------------------

		if (guid_flg==1 )
		{
			/*
		
			//if(ign2_ok )
			{
				//if (q>5||flg_q==0) 
					K_i_integ_acc *= 1.2;
				//K_w_yaw *=1.5;
				if (q>15||flg_q==0)	K_w_yaw= 1.5*PsoVar[6]*k_ramp*2.937/(q);
				else 		K_w_yaw= 0.5*PsoVar[0]*k_ramp*0.8368/(q);

		
				
			}
			/*
			K_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kwp_hgv2,NUM_H_Mach,stride);//
			K_i_integ_acc = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kia_hgv2,NUM_H_Mach,stride);//
			K_w_yaw = K_w_pitch;//*/
			
			K_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kwp_hgv3,NUM_H_Mach,stride);//
			K_i_integ_acc = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,Kia_hgv3,NUM_H_Mach,stride);//
			K_w_yaw = K_w_pitch;//*/
			
/*
		K_w_pitch =  k_ramp * 0.75 *interpol_MH(mach330, hm, k_w_acc8);
		//Ki_w_pitch =  k_ramp *0.75 *interpol_MH(mach330, hm, ki_w_acc8);
		K_i_integ_acc = 1.*k_ramp * interpol_MH(mach330, hm, k_i_acc8);
		K_p_integ_acc = 0.;//
		K_w_yaw = K_w_pitch;//*/
		}
		
		
	}
	//============================  End HGV =======================
	else
	{
		k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);
		
		K_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_w_acc61,NUM_H_Mach,stride);//
		K_i_integ_acc = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc61,NUM_H_Mach,stride);//
		Ki_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,ki_w_acc6,NUM_H_Mach,stride);//

		
		if (flg_q == 1) 	Ki_w_pitch *= 0.7;//
		else 				Ki_w_pitch *= 0.0;//
		//if(q>60 || flg_q)	Ki_w_pitch =-0.3202 ;
		if(q>10 || flg_q)	Ki_w_pitch =0.685*-0.3202 ;
			 
		if (flg_q || q>150.)
		{
			if(q>160)		K_i_integ_acc *=0.405;//*  ki_acc;
			else if(q>60)	K_i_integ_acc *=0.9;//* ki_acc;
			K_w_pitch =0.35*(-0.06362*q + 4.241) / (q + 2.03);//
		}//*/
		K_w_yaw = K_w_pitch;
			
			if(flg_q && (guid_flg!=1 ))
			{
				K_w_pitch *= 0.73*gains_interpols(q,size_cond4,q_cond4,Kw_cond41);
				//K_i_integ_acc *= 0.93*gains_interpols(q,size_cond4,q_cond4,Ki_cond41);
			}//*/
			
//--------------
		if (guid_flg==1 )
		{
			
			if(flg_q)
			{
				K_w_pitch *= 0.73*gains_interpols(q,size_cond4,q_cond4,Kw_cond41);
				K_i_integ_acc *= 0.93*gains_interpols(q,size_cond4,q_cond4,Ki_cond41);
			}
			else
			{
				K_w_pitch *= gains_interpols(q,size_cond4,q_cond4,Kw_cond42);
				K_i_integ_acc *= 0.65*gains_interpols(q,size_cond4,q_cond4,Ki_cond42);
			}//*/
			K_w_yaw = K_w_pitch;//*/
		/*****************************************************/

			//if(ign2_cmd==1)
			if(ign2_ok)
			{
				
				//if(q>31)K_w_roll=1.*(0.2942) / (q + 0.05027 );
				if(q<4.5)K_w_roll=0.9*(0.2942) / (q + 0.05027 );
				else if(q<6)K_w_roll=0.6*(0.2942) / (q + 0.05027 );
				
				if(q>10 || flg_q)	Ki_w_pitch =0.985*-0.3202 ;
				if(q<5.5) K_p_integ_roll=1.8*(0.008412*q + 0.3195) / (q +  0.0233 );
			   
				if(q<6)            K_w_yaw =0.6*(-0.06362*q + 4.241) / (q + 2.03);
				K_i_integ_acc=0.4*(0.6042) / (q + -1.045);
				
				
				if(q>100)		K_i_integ_acc=1.5*(0.6042) / (q + -1.045);
				else if(q>57)	K_i_integ_acc=.8*(0.6042) / (q + -1.045);
				else if(q>12)	K_i_integ_acc=.6*(0.6042) / (q + -1.045);
				else if(q>5.5)	K_i_integ_acc=.4*(0.6042) / (q + -1.045);
				else 			K_i_integ_acc=0.55*(0.6042) / (q + -0.9);
				
				//if(flg_q)	K_i_integ_acc *=0.7;
				//K_p_integ_acc =	0.01*(0.002264*q*q + -0.07814 *q +  0.6267 ) / (q + -1.437);
				//if(q<2.)K_i_integ_acc=0.1*(0.6042) / (q -0.1);//*/
				
				//	if(q<2)K_i_integ_acc =0.1* k_ramp*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc7,NUM_H_Mach,stride);//									

			}
			else//if(ign2_cmd==0)
			{

				if(q<60)   K_w_yaw =K_w_pitch=0.25*(-0.06362*q + 4.241) / (q + 2.03);
 
				if(q>10 && flg_q)		Ki_w_pitch =0.45*-0.3202 ;
				if(q<70 && flg_q==0)	Ki_w_pitch =0.2033035*-0.3202 ;
				//K_i_integ_acc=0.2*(0.6042) / (q + -1.045);
				
				if(q>57)		K_i_integ_acc=0.6*(0.6042) / (q -1.045);
				else if(q>12)	K_i_integ_acc=0.45*(0.6042) / (q -1.045);
				else if(q>5.5)	K_i_integ_acc=0.2*(0.6042) / (q -1.045);
				else 			K_i_integ_acc=0.1*(0.6042) / (q -0.1);
				K_w_pitch *=k_ramp;
				K_w_yaw *=k_ramp;
				K_i_integ_acc *=k_ramp;
				Ki_w_pitch *=k_ramp;//*/
			}//*/
		}
			//K_w_pitch *=k_ramp;
			//K_w_yaw *=k_ramp;
			//K_i_integ_acc *=k_ramp;
			//Ki_w_pitch *=k_ramp;//*/
			
	//============================  End  =======================
	/*
		 K_w_pitch =  (1. - k_ramp) *K_w_pitch55 + k_ramp * 0.75 *interpol_MH(mach330, hm, k_w_acc);
		//if(q<60 )
			Ki_w_pitch =  k_ramp *0.75 *interpol_MH(mach330, hm, ki_w_acc);
		//else Ki_w_pitch=0;
		
         K_i_integ_acc = 1.*k_ramp * interpol_MH(mach330, hm, k_i_acc);
         K_p_integ_acc = 0.;//
		 K_w_yaw = K_w_pitch;//*/
		 
		 	// K_i_integ_acc =.15*(-0.00226*q+1.44)/(q+0.3751)*2.2053;// *1.1;//0.8;
	 //K_p_integ_acc = 1.9*(-0.18547*q+0.1774)/(q*q-2.167*q+1.464)*0.2;
	}//*/
//============================  End  =======================
  }



}

// ------------------------End of PilotGain-----------------------------
/////////////////////////////////////////////////////////////////////////////
void AutoPilot(char mod)
 {
	static double x1_old, z1_old, y1_old, x2_old, z2_old, y2_old;
   double x1_new, z1_new, y1_new, x2_new, z2_new, y2_new;
  // double Ts = 0.01;
   double dphi;

   double Gama_sat,in_integ_pitch, in_integ_gama,in_integ_yaw;
   double cos_phi, sin_phi, wzr, wyr;
   delec0= delrc0=0.0;
	if ((fabs(Xm)<=20.) && (t <= t_ctrl)) 
	//if (l_launcher < 20. && t <= t_ctrl)//1.) // For C
	{
      Ayb_filter = Azb_filter = 0.0;
      delec = delrc = delac = 0.0;
	  delec0 = delrc0 = 0.0;
      z1_old = y1_old = 0.0;
      in_integ_pitch = out_integ_wz = out_integ_wy = 0.0;
	  out_integ_pitch = out_integ_psi = 0.0;
      out_integ_roll = out_integ_yaw = 0.0;
	  out_integ_gama=0;
	  gama_flg=gama_cnt=0;

      sepflg = sepflg2=flg_stage=oi_flg=BeltCmd=sep_fb=0;
	  k_ramp=q_old=0;
	  q_cunter=q_cunter1=q_cunter2=pik_q=flg_q=flg_q2=q_max=0;
	  tt=t_2=t_vc=0.;
	  ss_6=ign2_ok=ign2_ok5=0.;
	  IntgVzRespP=0;
      
      return;
    }

   //Teta_sat = 4. * (.03 + 0.008 * q);
   Psi_sat = Teta_sat;
   // Gama_sat =0.2;

   //if (q < 15)	Roll_sat = 3. * (0.1396 + 0.03499 * q);
   //else			Roll_sat = 3. * (0.6632);

   // --------------angular velocities--------------------------

 if (s_s == 3 || s_s == 4 || s_s == 5) 
	{
		Wx_filter = (1. * Wb(0,0) + 9. * Wx_filter) / 10.;
		Wy_filter = (1. * Wb(1,0) + 20. * Wy_filter) / 21.;
		Wz_filter = (1. * Wb(2,0) + 20. * Wz_filter) / 21.;
	}
	 //else if (sepflg==0)  
	 else if (s_s < 3) 
	{
		if (sepflg==0)  
		{
		Wx_filter = (1. * Wb(0,0) + 3. * Wx_filter) / 4.;
		Wy_filter = (1. * Wb(1,0) + 3. * Wy_filter) / 4.;
		Wz_filter = (1. * Wb(2,0) + 3. * Wz_filter) / 4.;
		}
		else
		{
		Wx_filter = (1. * Wb(0,0) + 0. * Wx_filter) / 1.;
		
		z1_new = 0.5864 * z1_old + 1. * Wb(2,0);
		Wz_filter = -0.17969 * z1_old + 1.22 * Wb(2,0); // 5.8
		z1_old = z1_new;

		y1_new = 0.5864 * y1_old + 1. * Wb(1,0);
		Wy_filter = -0.17969 * y1_old + 1.22 * Wb(1,0);
		y1_old = y1_new;
		}
	}
	else 
	{
		Wx_filter = (1. *(Wb(0,0) + 0. * Wx_filter)) / 1.;
		//Wy_filter = (1. * Wb(1,0) + 2. * Wy_filter) / 3.;
		//Wz_filter = (1. * Wb(2,0) + 2. * Wz_filter) / 3.;
	}
   // ----------------------------------------------
 //  if ((s_s == 6)) // &&(q>40.||flg_q==1)&&sepflg==1)
   if ((s_s == 6))// || (s_s <3 && sepflg&& gamac_flg==0)) 
   {
		z1_new = 0.5864 * z1_old + 1. * Wb(2,0);
		Wz_filter = -0.17969 * z1_old + 1.22 * Wb(2,0); // 5.8
		z1_old = z1_new;

		y1_new = 0.5864 * y1_old + 1. * Wb(1,0);
		Wy_filter = -0.17969 * y1_old + 1.22 * Wb(1,0);
		y1_old = y1_new;
		
   }
	//---------------------------------------------
	 az_b = sin(phim) * Ab(1,0)/9.81 + cos(phim) * Ab(2,0)/9.81;
	 Azb_filter = (az_b + 3.*Azb_filter)/ 4.;
	 ay_b = cos(phim) * Ab(1,0)/9.81 - sin(phim) * Ab(2,0)/9.81;
	 Ayb_filter = (ay_b + 3.*Ayb_filter)/4. ;  // for 1.0 sec
	
   // ----------------------------------------------

   wzr = cos(phim) * Wz_filter + sin(phim) * Wy_filter;
   wyr = -sin(phim) * Wz_filter + cos(phim) * Wy_filter;
   // !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
   if (s_s == 3 || s_s == 5) {
      wzr = Wz_filter;
      wyr = Wy_filter;
   }
   // !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
	wy_compensate  = K_w_yaw * wyr;
	wy_compensate1  = K_w_psi * wyr;
	
	wz_compensate  = K_w_pitch * wzr;
	wz_compensate1 = K_w_pitch1 * wzr;
	wz_compensate2 = K_w_pitch2 * wzr;
	wx_compensate  = K_w_roll * Wx_filter ;


  if ((s_s == 3) || (s_s == 5)) 
  {
    if (Vm_t < 2.0) Vm_t = 2.0;
    // alfa_dot = (cos(tetam) * magg) / Vm_t + wzr;
	alfa_dot = wzr + mag_g * cos(tetam) / Vm_t;
    wz_compensate = K_w_pitch * alfa_dot;
  }
  else wz_compensate = K_w_pitch * wzr;

	if(sepflg && oi_flg==0&& gamac_flg==0)
   {
	oi_flg=1;
	out_integ_pitch=0.;
	out_integ_wz=0.;	
	
	out_integ_yaw=0.;
	out_integ_wy=0.;
	out_integ_psi=0;
	
	in_integ_pitch = 0.0;

	out_integ_roll=0.;
	IntgVzRespP=0;
//	delrc0=0;
   }

   // ------------------roll channel-------------------------------------
   du_roll = phim;
   out_integ_roll += K_i_integ_roll * du_roll * Ts;
   du_roll = limit(du_roll, Roll_sat, -Roll_sat);
   if (q < 10. && s_s == 1 && pik_q == 0)out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   else                                  out_integ_roll = limit(out_integ_roll, 0.2, -0.2);
   //if (s_s > 7 ||( sepflg ))	out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   du_compensate1 = out_integ_roll + K_p_integ_roll * du_roll; // */
   delac = (-du_compensate1 - wx_compensate);
   // ------------------yaw channel---------------------------------------
   //if (psic_flg==0 || s_s>2)
	if (psic_flg==0 ||(psic_flg==2 && s_s==1) || s_s>2) 
   {
   
		Acc_sat = q;

		if (s_s == 3 || s_s == 5) 
		{
		  du_yaw = limit(du_yaw, 5. * d2r, -5. * d2r);
		  out_integ_yaw = 0.;
		}
		if (s_s == 6) du_yaw = limit(du_yaw, 2. * Acc_sat, -2. * Acc_sat);
		out_integ_yaw += K_i_integ_acc * du_yaw * Ts;
		out_integ_yaw = limit(out_integ_yaw, 0.35, -0.35);
		if (pik_q == 1 && s_s <3)	out_integ_wy += wyr * Ts * K_p_integ_teta1 * 3.;//v15
		else if (s_s == 6)
		{		
			//if (q>100 && flg_q==0) out_integ_wy += wyr * Ts * Ki_w_pitch*1.5;
			//else 
			out_integ_wy += wyr * Ts * Ki_w_pitch*1.0;
		}
		else	out_integ_wy = 0.;
		
		if (sepflg && s_s <3)out_integ_wy=0;
		
		
		out_integ_wy = limit(out_integ_wy, q / 40., -q / 40.);
		du_compensate1 = out_integ_yaw + K_p_integ_acc * du_yaw;
		delrc0 = (du_compensate1 - wy_compensate - out_integ_wy);//*/
		
   }
   else
   {
   
		if (q < 10 && pik_q == 0)	du_yaw = limit(du_yaw, Psi_sat * 0.01, -Psi_sat * 0.01);
		out_integ_wy += wyr * Ts * K_p_integ_psi * 3.;
		out_integ_wy = limit(out_integ_wy, out_integ_wy_limit, -out_integ_wy_limit);
		du_yaw = limit(du_yaw, du_psi_limit, -du_psi_limit);
		in_integ_yaw = limit(du_yaw, in_integ_psi_limit, -in_integ_psi_limit);
		out_integ_psi += K_i_integ_psi * in_integ_yaw * Ts;
		out_integ_psi = limit(out_integ_psi, out_integ_psi_limit, -out_integ_psi_limit);
		du_compensate1 = out_integ_psi + K_p_integ_psi * du_yaw;
		delrc0 = du_compensate1 - wy_compensate1 - out_integ_wy;//*/
   }
   // --------------------pitch channel---------------------------------
   if (s_s == 1 )//|| s_s == 2) 
   {
      if (q < 10 && pik_q == 0)	du_pitch = limit(du_pitch, Teta_sat * 0.1, -Teta_sat * 0.1);
	
       if (pik_q == 1)			out_integ_wz += wzr * Ts * K_p_integ_teta1 ;//* 3.;//1300p3
     /*
	 out_integ_wz = limit(out_integ_wz, 0.25, -0.25);
      du_pitch = limit(du_pitch, Teta_sat, -Teta_sat);
      in_integ_pitch = limit(du_pitch, Teta_sat * 0.033, -Teta_sat * 0.033);//*/
	  
	  
	  du_pitch = limit(du_pitch, 2.*Teta_sat, -2.*Teta_sat);//1300p3
      in_integ_pitch = limit(du_pitch, 5.*d2r, -5.*d2r);//1300p3
	 /* if (sepflg ) 
	  {
	  out_integ_wz = 0.0;//1300p3
	  in_integ_pitch = du_pitch;//1300p3
	  }//*/
	  
      out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
      if (q < 10 && pik_q == 0)	out_integ_pitch = limit(out_integ_pitch, 0.05, -0.05);
      else						out_integ_pitch = limit(out_integ_pitch, 0.15, -0.15);
      du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
      delec0 = du_compensate1 - wz_compensate1 - out_integ_wz;
   }
   // ..............................................
   else if (s_s == 2) 
   {
	   if (gamac_flg==0)
	   {
	  	out_integ_wz += wzr * Ts * K_p_integ_teta1 ;//* 3.;//1300p3
		out_integ_wz = limit(out_integ_wz, out_integ_w_limit, -out_integ_w_limit);
		
		     // if (sepflg ) {out_integ_wz = 0.0;}//1300p3
		du_pitch = limit(du_pitch, du_pitch_limit, -du_pitch_limit);
		in_integ_pitch = limit(du_pitch, in_integ_pitch_limit, -in_integ_pitch_limit);
		out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
		out_integ_pitch = limit(out_integ_pitch, out_integ_limit, -out_integ_limit);
		du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
		delec0 = du_compensate1 - wz_compensate1 - out_integ_wz; //*/
	   }
	   else
	   {
		   
      du_pitch = limit(du_pitch, Teta_sat * 2., -Teta_sat * 2.);
      du_compensate1 = K_p_integ_teta2 * du_pitch;
      du_gama = limit(du_gama, 0.2, -0.2);
      out_integ_gama += K_i_g * du_gama * Ts;
      out_integ_gama = limit(out_integ_gama, .4, -.4);
      du_compensate2 = out_integ_gama + K_p_g * du_gama;
      delec0 = (du_compensate2 + du_compensate1 - wz_compensate2);
      out_integ_pitch = 0.;
      out_integ_wz = 0.;

   
	   }
   } // */
   // ..............................................
   else if (s_s == 3 || s_s == 5 || s_s == 6) {

      if (s_s == 3 || s_s == 5) 
	  {
         du_pitch = limit(du_pitch, 5. * d2r, -5. * d2r);
         out_integ_pitch = 0.;
         out_integ_wz = 0.;
      }
      if (s_s == 6)	du_pitch = limit(du_pitch, du_pitch_limit, -du_pitch_limit);
      out_integ_pitch += K_i_integ_acc * du_pitch * Ts;
      out_integ_pitch = limit(out_integ_pitch, out_integ_limit, -out_integ_limit);
      out_integ_wz += wzr * Ts * Ki_w_pitch;
      out_integ_wz = limit(out_integ_wz, out_integ_w_limit, -out_integ_w_limit);
      du_compensate1 = out_integ_pitch + K_p_integ_acc * du_pitch; 
	  delec0 = du_compensate1 - wz_compensate - 1*out_integ_wz ;
   }

   if (s_s == 4||sepflg2)
      delec0 = delrc0 = 0.;
  
     //if (s_s == 6)	delec0 = delrc0 = delac =0.;

   if (sepflg ) {
      delec0 = -delec0;
      delrc0 = -delrc0;
   }
   // ****************End of Loop***************************************

   // Transform the picth and yaw commands from body frame to execute frame.

   if ((fabs(Wx_filter) > (90. * d2r)) && (fabs(delac) > (14. * d2r)) && (s_s != 4.)) {
      delec = delrc = 0.0;
      out_integ_pitch = out_integ_yaw = out_integ_gama=0.0;
   }
   else if (s_s == 6. || s_s == 1. || s_s == 2.) {
      delec = delec0 * cos(phim) - delrc0 * sin(phim);
      delrc = delrc0 * cos(phim) + delec0 * sin(phim);
   }
   else {
      delec = delec0; // *cos(_phim) - delrc0*sin(_phim) ;
      delrc = delrc0; // *cos(_phim) + delec0*sin(_phim) ;
   }
   
}

//-----------------------End stages Gains---------------------
/////////////////////////////////////////////////////////////////////////////
void Outputs()
{
	//In rear view>>>  1 & 2 are in right side and 3 & 4 are in left side with clockwise order
	//Actuature + is clockwise 
	//Actuature - is anti-clockwise 
//------------------------------------------------
	if ((m_flag == 0) || (m_flag == 1 && s_s > 1 )) {
		delec = 0.;
		//delrc = delac = 0.;

	}
	if (m_flag == 0 || m_flag == 1) {
		delrc = delac = 0.;
	}
	//if(StopCtrlCmd && sepflg==0)//&& s_s<3)	
	//if(StopCtrlCmd && (s_s<3 || sepflg2))	
	if((StopCtrlCmd && s_s<3) || sepflg2)	
	{
		delrc = delac = delec=0.;//ocv14
		//return;
	}
	
	double lim=24;
	//if(s_s==6 && q>60)	lim = 20;

   double rudder_limit = lim * d2r - (fabs(delec) + fabs(delac));
   if (rudder_limit < 6. * d2r)
      rudder_limit = 6. * d2r;
   delrc = limit(delrc, rudder_limit, -rudder_limit);
   double delta_delrc = 6. * d2r - fabs(delrc);

   double elevator_limit = lim * d2r - (fabs(delac) + fabs(delrc));
   if (elevator_limit < 9. * d2r)
      elevator_limit = 9. * d2r;
   delec = limit(delec, elevator_limit, -elevator_limit);
   double delta_delec = 9. * d2r - fabs(delec);

   double aileron_limit = lim * d2r - MAX(fabs(delec), fabs(delrc));
   if (aileron_limit >= 9. * d2r)
      aileron_limit = 9. * d2r + delta_delrc + delta_delec;
   if (aileron_limit < 9. * d2r)
      aileron_limit = 9. * d2r;

   if ((t > 1.) && (q < 10.) && (s_s == 1) && pik_q == 0) {
      if ((alfab_g > 7. * d2r ) || (flag_alfa == 1)) {
         aileron_limit = 4. * d2r; // - max(fabs(delec),fabs(delrc));
         flag_alfa = 1.;
      }
   }
   // */
   delac = limit(delac, aileron_limit, -aileron_limit); // */

  if (s_s == 4) {
    delrc = 0.0;
    delec = 0.0;
  }
	dac[0] = (delac - delrc - delec)*r2d;
	dac[1] = (delac + delrc - delec)*r2d;
	dac[2] = (delac + delrc + delec)*r2d;
	dac[3] = (delac - delrc + delec)*r2d;
	
	//1300C
	double finlim = 25.;
	if(s_s==6 && hgv_flg==0)	
	{
		//finlim = 20;
		if(q>60)	finlim = 20;
	}
	
	dac[0] =  limit(dac[0],finlim,-finlim);
	dac[1] =  limit(dac[1],finlim,-finlim);
	dac[2] =  limit(dac[2],finlim,-finlim);
	dac[3] =  limit(dac[3],finlim,-finlim);
	
//-------------------------------------
/*	if(t<100. && ((_100hz_counter%10)==0))
	{
	char str2[256];
	char str3[256];
	char str4[256];
	sprintf(str2," stage:- %d tetam:%2.2f psim:%2.2f phim:%2.2f ",s_s,tetam*r2d,psim*r2d,phim*r2d);//m273
	sprintf(str3," delec0:%2.2f delrc:%2.2f delac:%2.2f ",delec0*r2d,delrc*r2d,delac*r2d);//m273
	sprintf(str4," dac1:%2.2f dac2:%2.2f dac3:%2.2f  dac4:%2.2f ",dac[0],dac[1],dac[2],dac[3]);//m273

	outscreen(1,4,str2);
	outscreen(1,5,str3);
	outscreen(1,6,str4);
	}//*/
	/*
	for(int j=0;j<4;j++)
	  {
		Dig[j]=2.0475*(de2di(dac[j])-7191.);														//without actuator
		vOut[j]=Dig[j]*5./4095.;														//without actuator
		OutVolt(j,vOut[j]); 														//without actuator
		Dig2[j]=de2di(dac[j]);														//without actuator
	  }
	 SendFrame(Dig2,4);//with actuator with d2a	

	if(Exteraflg==1)return; //*/
		

  
return;

}//End of Outputs

float interpol_MH(double m, double a, float mx[11][13])
{
   float h_t[11] = {0., 5.e3, 10.e3, 15.e3, 20.e3, 25.e3, 30.e3, 35.e3, 40.e3, 45.e3, 50.e3};
   float mach_t[13] = {1.5, 3., 4., 5., 6., 7., 8., 9., 10., 11., 12., 13., 14.};

   if (m <= 1.5)	m = 1.5;
   if (m >= 14.)	m = 14.;
   int ma = 11, mm = 13, i, j;
   float c1, c2, c, S = 0;
   S = (a >= 0) ? 0 : (a = -a);
   for (i = 1; i < ma && a > h_t[i]; i++);
   i = (--i == ma - 1) ? ma - 2 : i;
   for (j = 1; j < mm && m > mach_t[j]; j++);
   j = (--j == mm - 1) ? mm - 2 : j;
   c1 = mx[i][j] + (mx[i][j + 1] - mx[i][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c2 = mx[i + 1][j] + (mx[i + 1][j + 1] - mx[i + 1][j]) * (m - mach_t[j]) /
       (mach_t[j + 1] - mach_t[j]);
   c = c1 + (c2 - c1) * (a - h_t[i]) / (h_t[i + 1] - h_t[i]);
   return (S) ? -c : c;

}

/////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////
void Destruct()
{
	
  double dx_tr, dy_tr, dz_tr;
	dx_tr = Xtrgt - Xm ;
	dy_tr = Hme-Ht ;
	dz_tr = Ztrgt - Zm ;

	if(destruct_flg==0)
	{
		//if (t>=1)				//destruct_flg = 1;
		if (s_s ==1)			destruct_flg = 1;
		else 					destruct_flg=0;
	}
	else if(destruct_flg==1)
	{		
		//if (t>=10)	
		if(Hme >=5000)			destruct_flg = 2; 
		else 					destruct_flg = 1; 
	}
	else if(destruct_flg==2)
	{
		//if (t>=20)	
		if(Xm >=20000)			destruct_flg = 3; 
		else 					destruct_flg = 2;
	}				
	else if(destruct_flg>=3)
	{
		//if (t>=80)	
		if(Hme <=15000 && Vym<=0)
		{
			destruct_flg = 4; 
			CWarHead_Cmd=enemyzone;
//			WarHead(CWarHead_Cmd);
		}
		else 					
		{
			destruct_flg = 3;
			CWarHead_Cmd=startflight;
//			WarHead(CWarHead_Cmd);
		}
	}	
	 
	char str[200];
	sprintf(str," the output is :   %d",destruct_flg);
//	outscreen(1,22,str);

}//End of Destruct
/////////////////////////////////////////////////////////////////////////////
int sign(double sg)
{
	if(sg>0.) return 1;
	return -1;
}

double limit(double var , double max_val , double min_val)
{
	if(var>=max_val)       return max_val;
	else if(var<=min_val)  return min_val;
	return var;
}
////////////////////////////////////////////////////////////////////////
double max(double value1, double value2)
{
 return ( (value1 > value2) ? value1 : value2);
}
//////////////////
double look2_binlxpw(double _hm, double _Mach,double H_tab[],double Mach_tab[],float  table[],unsigned int NU_H_M[],unsigned int stride)
{

  double fractions[2],frac,yL_0d0,yL_0d1;
  unsigned int bpIndices[2],bpIdx,iLeft,iRght;

  if (_hm <= H_tab[0]) 
  {
    iLeft = 0;
    frac = (_hm - H_tab[0]) / (H_tab[1] - H_tab[0]);
  } 
  else if (_hm < H_tab[NU_H_M[0]]) 
  {
    bpIdx = NU_H_M[0] >> 1;
    iLeft = 0;
    iRght = NU_H_M[0];
    while (iRght - iLeft > 1) 
	{
      if (_hm < H_tab[bpIdx]) iRght = bpIdx;
      else iLeft = bpIdx;
      
      bpIdx = (iRght + iLeft) >> 1;
    }
    frac = (_hm - H_tab[iLeft]) / (H_tab[iLeft + 1] - H_tab[iLeft]);
  } 
  else 
  {
    iLeft = NU_H_M[0] - 1;
    frac = (_hm - H_tab[NU_H_M[0] - 1]) / (H_tab[NU_H_M[0]] - H_tab[NU_H_M[0]- 1]);
  }

  fractions[0] = frac;
  bpIndices[0] = iLeft;
  if (_Mach <= Mach_tab[0]) 
  {
    iLeft = 0;
    frac = (_Mach - Mach_tab[0]) / (Mach_tab[1] - Mach_tab[0]);
  } 
  else if (_Mach < Mach_tab[NU_H_M[1]]) 
  {
    bpIdx = NU_H_M[1] >> 1;/// Binary Search 
    iLeft = 0;
    iRght = NU_H_M[1];
    while (iRght - iLeft > 1) 
	{
      if (_Mach < Mach_tab[bpIdx]) iRght = bpIdx;
      else                 iLeft = bpIdx;
      bpIdx = (iRght + iLeft) >> 1;
    }
    frac = (_Mach - Mach_tab[iLeft]) / (Mach_tab[iLeft + 1] - Mach_tab[iLeft]);
  } else {
    iLeft = NU_H_M[1] - 1;
    frac = (_Mach - Mach_tab[NU_H_M[1] - 1]) / (Mach_tab[NU_H_M[1]] - Mach_tab[NU_H_M[1]- 1]);
  }
  bpIdx = iLeft * stride + bpIndices[0];
  yL_0d0 = table[bpIdx];
  yL_0d0 += (table[bpIdx + 1] - yL_0d0) * fractions[0];
  bpIdx += stride;
  yL_0d1 = table[bpIdx];
  return (((table[bpIdx + 1] - yL_0d1) * fractions[0] + yL_0d1) - yL_0d0) * frac + yL_0d0;
}

double gains_interpols(double x,int size,float  qMat[],float  gainsMat[])
{
	//int size = 140;
	//double *q=qMat;
	//double *g=gainsMat;// + idx*ng;
		
	if (x<=qMat[0]){
		return gainsMat[0];
	} else if (x>=qMat[size-1]){
		return gainsMat[size-1];
	} else {
		int i=1;
		while(qMat[i]<x){
			i++;
		}
		double x0 = qMat[i-1];
		double x1 = qMat[i];
		double g0 = gainsMat[i-1];
		double g1 = gainsMat[i];
		return g0 +(g1-g0) * (x - x0)/(x1 - x0);
	}
}
