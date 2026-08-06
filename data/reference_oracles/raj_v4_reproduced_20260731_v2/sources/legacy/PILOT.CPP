

//-----------------
#include"stdafx.h"
#include "m273n.h"
#include "aplt.h"


#include "guidance.h"

#include "K_ACC9.h"
#include "K_ACC61.h"
#include "K_ACC7.h"
#include "ACC_V8.h"
//#include "PSI_V51.H"
#include "PSI_V52.H"
#include "PSI_V6.H"
#include "PSI_V7.H"

#include "HGV_V1.H"
#include "qCond_V4.H"
//#include <cmath>
//#include <algorithm>

//#include "PSI_V52.H"
//#include "PSI_V6.H"

//-------------------------
extern int ign2_cmd;
int const H_n = 11;//3.;//2.;//11;
int const q_n = 11;
int const M_n = 13;
double q_table[q_n] ={ 0.3,7.,14.,21.,28.,35.,42.,49.,56.,63.,70} ;
double H_table[H_n] ={ 0.0, 5000.0, 10000.0, 15000.0, 20000.0, 25000.0, 30000.0, 35000.0, 40000.0,45000.0, 50000.0 } ;
double Mach_table[M_n] = { 0.5, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.0 };
unsigned int NUM_H_Mach[2]= { H_n-1, M_n-1 };
/////////////////////////////////////////
static const int N_QQ   = 13;
static const int N_MACH = 8;

static const double QQ_AXIS[N_QQ] = {
    1.0000, 2.0000, 3.5000, 5.0000, 7.0000, 10.0000, 15.0000, 20.0000, 30.0000, 40.0000, 55.0000, 70.0000, 80.0000
};

static const double MACH_AXIS[N_MACH] = {
    0.7000, 1.0000, 1.5000, 2.0000, 3.0000, 5.0000, 7.0000, 11.0000
};

struct GainSet {
    double K_p_integ_accI;
    double K_i_integ_accI;
    double K_w_pitchI;
    double Ki_w_pitchI;
};
static GainSet get_gains(double qq, double mach1);
/////////////////////////////////////////
int stride =H_n;
double look2_binlxpw(double _hm, double _Mach,double H_tab[],double Mach_tab[],
  float  table[],unsigned int NU_H_M[],unsigned int stride);
double gains_interpols(double x,int size,float  qMat[],float  gainsMat[]);
  
float interpol_MH(double m, double a, float mx[11][13]);
//-----------------------------
double finlim1;
int cmdFed;
void  SendFrame(unsigned int [],int);
//void SendFrame(unsigned int *,int);
//int  de2di(double t);

int SDmode1=0,SDmode2=0,SDmode3=0,SDmode4=0,SDmode5=0,TVC_sf=0;

extern float vOut[6];
extern unsigned int Dig[6];
extern unsigned int Dig2[6];
extern mat3x1 Aff;
double delec0, delrc0;
double x1_old=0., z1_old=0., y1_old=0.,t_stv0=0.;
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
double K_w_pitch22,K_i_integ_teta22,K_p_integ_teta22,K_p_integ_teta0,K_w_yaw22,K_w_yaw33;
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
int first_stage_8 = 0, tvc_flg = 1;
double euler_d[3] = {10, 70., 0.};
double lambda_;
int flg_s8 = 0;
int flg_sign_s8 = 0;
double psi_command, teta_command;
double t_s8;
double rng_tvc, qold, defq = 0, del_tvc = 0;
double a_tab[3], tab_b[3];
double du_gama_lmt=0.2,out_integ_gama_lmt=0.4;
double K_w_psi,K_p_integ_psi,K_i_integ_psi;

/////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////
//   This routine calculates the dynamic pressure.
void DynPress()
{
  double      rhot2,rhot3,rhot1;
  double    para1_1=1.450427886e-4 ;
  double    para2_1=13.99548426;
  double    para1_2=1.672038698e-4;
  double    para2_2=13.90685586;
  double    para1_3=2.2792106e-4;
  double    para2_3=13.238985471+.003;

  if(Hme<4000)    rhot1=(para2_1+Hme*para1_1);
  else if(Hme<11.e3)  rhot1=(para2_2+Hme*para1_2);
  else            rhot1=(para2_3+Hme*para1_3);
  rhot2=floor(rhot1);
  rhot3=rhot1-rhot2;
  rhot3=pow(2,rhot3)*pow(2,rhot2);
// Find the dynamic pressure .
  q_new=Vm_t_2/rhot3;
  
   if (s_s > 5. && q_new < q_old)	q_cunter++;
   else								q_cunter = 0.;

   if (q_cunter > 3. && flg_q == 0) 
   {
      flg_q = 1;
      q_max = q_new;
   }

   if (s_s < 3 && q_new < q_old)	q_cunter1++;
   else								q_cunter1 = 0.;

	if (100 < q_cunter1) q_cunter1 = 100;
	if (100 < q_cunter) q_cunter = 100;

   if ( q_cunter1 > 5. && pik_q == 0)
      pik_q = 1;

   q_old = q_new;

   q = q_new;


}//End of DynPress
 void PilotGain(void) 
 {
   DynPress();


   if (q <= 0.001)				q = 0.001;
   if ((s_s < 2) && (q < 0.03))	q = 0.03;

    mach330 = Vm_t / 330.; // mach;//in oc mach isn't modeling

	out_integ_limit=0.35;
	out_integ_w_limit=q/40.;
	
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
if(s_s == 1 )//||s_s == 2) 
{
             double PsoVar[11] ={1.19888,   1.96301, 0.729759,  0.86838,   2.41807,  1.14524,   1.3611,  1.04705,  2.13715,  1.18382,};
		if(pik_q == 0)		
		{
			 if (q < 16.) 
			{

				K_w_roll =  0.576* (0.015 * q + 1.024) / (q + 0.0);
				K_p_integ_roll=( -0.0002884 *q*q*q + 0.5219*q*q + -2.197*q + 13.58) /(q*q*q + -12.75*q*q + 95.65*q + -14.34);
	  		    K_p_integ_roll = 0.5*0.9 * (0.0687 * q + 3.0) / (q + 0.0);
				K_i_integ_roll = 0.8 * (0.094 * q + 0.58) / (q + 0.0);

				K_w_pitch1 =0.070* 1.18382*1.10638*(1.5 / q + 0.125)* 0.84;///AND HER 
				K_p_integ_teta1 = 0.555408*(4.5 / q + 0.35 );//* 0.605;//;// HER
				K_i_integ_teta=0.0002*2.9*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);//her

				K_w_yaw =0.482* K_w_pitch1;
				K_p_integ_acc =0.07995*(0.5 / q);
				K_i_integ_acc =0.0210889*(1.0 / q)*0.23;
			    K_w_pitch1 = 1.08382*0.1*1.55*(1.5 / q + 0.125)* 0.4;
			  
			
				
///////////////////////////////////////////////////////////////////////////////////////////////////////////
	  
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
				k_ramp =0.00851* ramp(t_q_p00, t_q_p00 + 3.0, t, 1);
				 // if(q>40){
				   K_p_integ_teta1 = 0.43093452*K_p_integ_teta00*0.75;// * (1. - k_ramp) + k_ramp * 40. / (q);
				   K_w_pitch1 = 0.4142236*(1.5 / q + 0.125)* 1.2;             
				   K_i_integ_teta=1.55*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);

				K_w_roll = 0.1*1.96301*1.05983*(0.5 / q);
		        K_p_integ_roll =0.019*(1.62 / q);// fcu 1.2    1.262
		        K_i_integ_roll = 0.130*(0.15 / q);
			    
				
				if (q>50){
				K_p_integ_acc =1.10027*(0.5 / q)*0.21;	
				K_i_integ_acc = 0.60069*(1.0 / q)*0.123;}
				else{
				   if (q>40. && q<48.8){
					K_p_integ_acc =2*(0.5 / q)*0.21;	
				    K_i_integ_acc = 0.0001189*(1.0 / q)*0.123;}
					else {   
				    K_p_integ_acc =1.5*(0.5 / q)*0.21;	
				    K_i_integ_acc = 0.6889*(1.0 / q)*0.123;}}
					  
				       
			      
				
				     
				
				
				
				
			  	K_w_yaw = 1*1.4* K_w_pitch1;


		        if (q>16 && q< 55.) K_w_yaw = 1*0.800* K_w_pitch1;
				
				// if (q>50){
				// K_p_integ_acc =1.10027*(0.5 / q)*0.21;	
				// K_i_integ_acc = 0.50069*(1.0 / q)*0.123;}
				// else{
				// K_p_integ_acc =0.5*(0.5 / q)*0.21;	
				// K_i_integ_acc = 0.150889*(1.0 / q)*0.123;}   
			  	// K_w_yaw = 1*1.4* K_w_pitch1;


		        // if (q>16 && q< 55.) K_w_yaw = 1*1.0103* K_w_pitch1;
				
				
		
				   
			      
      
				
//////////////////////////////////////////////////////////////////			   
			   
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
		
		
////////////////////////////////////////////////////////////////////////////////////
		  else
		{

         k_ramp = ramp(t_q_p0, t_q_p0 + 3.0, t, 1)*0.08;

         K_w_pitch1 =K_w_pitch11 *2.999945685;// (1. - k_ramp) + k_ramp * 3.5 * 7. / (q);
         K_i_integ_teta = K_i_integ_teta11 *1.17;// (1. - k_ramp) + k_ramp * 100. / (q);
         K_p_integ_teta1 = K_p_integ_teta11 *0.0387;// (1. - k_ramp) + k_ramp * 30. * 3. / (q);

////////////////////////////////////////////yaw////////////////////////////////////////////////////////
       if (q>70) {K_i_integ_acc = (K_i_integ_acc11 * (1. - k_ramp) + k_ramp * 4.1 / q);
                  K_p_integ_acc = K_p_integ_acc11 *0.4;}
				  
       else {  
         K_i_integ_acc = (K_i_integ_acc11 * (1. - k_ramp) + k_ramp * 4.1 / q);
	     K_p_integ_acc = K_p_integ_acc11 *0.5;}
		 K_w_yaw = (K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 10. / q);
		 
		 
// ------------------------------------------------------------------------------------------------
        K_w_roll = 0.1*1.96301*1.05983*(0.5 / q);
		K_p_integ_roll =0.019*(1.62 / q);
		K_i_integ_roll = 0.130*(0.15 / q);
		
        
		if (q>50 && q<57)	     K_i_integ_acc = K_i_integ_acc11*0.4 ;

if (q>50)	K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1 * 15. / q;
		
		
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
//	K_i_integ_teta *=2.3;
   }
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   /*K_p_integ_teta1 =  0.00523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		    K_i_integ_teta =0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			K_p_integ_teta1 *= 1;
   
   */
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage2 Gains-----------------------------   
   else if (s_s == 2) 
   {
	k_ramp =0.21* ramp(t_q_p1, t_q_p1 + 1., t, 1);
//-----------------------------------roll-----------------------------------------	
		
		
		  if (q>49){
			   
			  K_w_roll =0.271*(0.5 / q);
			  K_p_integ_roll =0.032*(1.62 / q);// fcu 1.2    1.262
			  K_i_integ_roll = 0.135*(0.15 / q);
			 
			
			  
			  K_p_integ_teta1 = 0.00513*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		      K_i_integ_teta  = 0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			  K_w_pitch1      = 0.156*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
		
	          K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 15. / q;
  		      K_p_integ_acc =0.2580*(-0.1551*q + 11.31) / (q*q + -4.458*q + 33.71);
		      if(q<2.6 )    K_i_integ_acc=0.00171*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//
		      else 
	 	      { K_i_integ_acc=0.57*0.571*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//TE THE PROPLEM
		      }  
		      K_p_integ_acc = K_p_integ_acc11 *1;// (1. - k_ramp) + k_ramp * 2.4 / q;
		      }
		  else{
     		K_w_roll =0.271*(0.5 / q);
			K_p_integ_roll =0.032*(1.62 / q);// fcu 1.2    1.262
			K_i_integ_roll = 0.135*(0.15 / q);
//------------------------------------pitch---------------------------------------
			// if (q>30){
			    // K_p_integ_teta1 =  0.00523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		        // K_i_integ_teta =0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			// K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);}
            // else {
				// K_p_integ_teta1 =  0.6523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		        // K_i_integ_teta =3.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
		 	    // K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			// }
		
			K_p_integ_teta1 =  0.0923*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		    K_i_integ_teta =0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
		 	K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			
//----------------------------------yaw---------------------------------------------
            if(q>25) {K_w_yaw = 1.2*K_w_yaw11* (1. - k_ramp) + k_ramp * 1.5 * 15. / q;}
			else {
		    K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 15. / q;}
  		    K_p_integ_acc =0.2580*(-0.1551*q + 11.31) / (q*q + -4.458*q + 33.71);
		    if(q<2.6 )    K_i_integ_acc=0.00171*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//
		    else 
	 	    {K_i_integ_acc=0.57*0.571*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//TE THE PROPLEM
			}
			if (q>25) {K_p_integ_acc = K_p_integ_acc11 *2.905;}
			else{
		    K_p_integ_acc = K_p_integ_acc11 *1.205;}// (1. - k_ramp) + k_ramp * 2.4 / q;
		  }


//-----------------------------------------------------------------------------------
		if (q>25){ K_i_integ_acc = 0.1889*(1.0 / q)*1.24;}
		else{K_i_integ_acc = 0.1889*(1.0 / q)*1.24;}
        t_q_p2 = t;
		k_ramp = 0.0;
		K_p_integ_acc33 = K_p_integ_acc;
		K_i_integ_acc33 = K_i_integ_acc;
		K_p_integ_roll33 = K_p_integ_roll;
		K_i_integ_roll33 = K_i_integ_roll;
		K_w_pitch33 =1* K_w_pitch1;
		K_w_roll33 = K_w_roll;//*/

   }
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage3 Gains-----------------------------   
   else if (s_s == 3) 
   {
	   	k_ramp = ramp(t_q_p2, t_q_p2 + 1.0, t, 1);

		K_w_roll = (1.0 - k_ramp) * K_w_roll33 + (k_ramp * 0.1) / (q + 0.01);
		K_p_integ_roll =(1.0 - k_ramp) * K_p_integ_roll33 + (k_ramp * 0.12 * 0.19 * 0.5) / (q + 0.1);
		K_i_integ_roll =(1.0 - k_ramp) * K_i_integ_roll33 + (k_ramp * 0.12 * 0.25) / (q + 3.0);
		K_w_pitch = 0.0*(1.0 - k_ramp) * K_w_pitch33 +(k_ramp * 1.5 * 0.2) / q ;
	  
		K_w_pitch = (1 * 0.5 * 0.2) / q ;//ocv14

		if (q>0.7)
		{
			if (guid_flg==0)  K_w_pitch*=3.5;
			else if (q>1.5) K_w_pitch*=8.5;
			else  K_w_pitch*=5.5;
		}
		K_i_integ_acc = 0.0;
		K_p_integ_acc = 0.0;
		if (guid_flg==1)
		{ 
			Ki_w_pitch =0;
			K_p_integ_acc = 0.003 / q;
		}		
		K_w_yaw = 0.5*K_w_pitch;
	 
		K_w_roll44 = K_w_roll;
		K_p_integ_roll44 = K_p_integ_roll;
		K_i_integ_roll44 = K_i_integ_roll;
		K_w_pitch44 = K_w_pitch;

      t_q_p3 = t;
      k_ramp = 0.;
	  
   }
   
   
   
   
   
   
   
   
   
   
   
   
   
 




// ----------------------------stage4 Gains----------------------------- 
   else if (s_s == 4) 
   {
		k_ramp = ramp(t_q_p2, t_q_p2 + 1.0, t, 1);

		K_w_roll = (1.0 - k_ramp) * K_w_roll33 + (k_ramp * 0.1) / (q + 0.01);
		K_p_integ_roll =(1.0 - k_ramp) * K_p_integ_roll33 + (k_ramp * 0.2 * 0.9 * 0.5) / (q + 0.1);
		K_i_integ_roll =(1.0 - k_ramp) * K_i_integ_roll33 + (k_ramp *0.2 * 0.25) / (q + 3.0);
		K_w_pitch = 1.*(1.0 - k_ramp) * K_w_pitch33 +(k_ramp * 1.5 * 0.2) / q ;//ocv14
		if (guid_flg==1) K_w_roll = 0.18 / (q + 0.1);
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
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
  // ----------------------------stage5 Gains----------------------------- 
   else if (s_s == 5.) 
   {
		k_ramp = ramp(t_q_p4, t_q_p4 + 3.0, t, 1);
		K_w_roll = (0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1));
		K_p_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1);
		K_i_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.15 / (q + 0.1);
		K_w_pitch = 0. * (1. - k_ramp) + k_ramp * .4 / (q);
		if (K_w_pitch > 30.)
		 K_w_pitch = 30.;

		K_i_integ_acc = 0.;
		K_p_integ_acc = 0.;

		//---------------
		if (guid_flg==0)    K_w_roll = 0.0798 / (q + 0.1);
		else K_w_roll = 0.18 / (q + 0.1);
		K_p_integ_roll = 0.109 / (q + 0.1);
		K_i_integ_roll =  0.01 / (q + 0.1);

		K_w_pitch = 0.4 / q;
		if (20.0 < K_w_pitch) K_w_pitch = 20.0;

		K_w_yaw = K_w_pitch;


		K_w_roll55 = K_w_roll;
		K_p_integ_roll55 = K_p_integ_roll;
		K_i_integ_roll55 = K_i_integ_roll;
		K_w_pitch55 = K_w_pitch;

		t_q_p5 = t;
		k_ramp = 0.;

   }
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage6 Gains-----------------------------
   else if (s_s == 6.) 
   {
		k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);

		out_integ_limit=0.35;
		out_integ_w_limit=q/40.;
		du_pitch_limit=2. * q;//
		K_p_integ_acc = 0.;
	 
    K_w_roll = (0.064/ q);
  if (flg_q == 1)  K_p_integ_roll =(0.0018671364/ q);
  else if (flg_q == 0&&q>80)  K_p_integ_roll =(0.00038671364/ q);
		else K_p_integ_roll = (0.254123*0.5 / q); 
		K_i_integ_roll = (0.0538499/ q);//

//============================  HGV =======================
  
    k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);
    
   // K_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_w_acc61,NUM_H_Mach,stride);//
    K_i_integ_acc = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc61,NUM_H_Mach,stride);//
    Ki_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,ki_w_acc6,NUM_H_Mach,stride);//
   // K_w_yaw = K_w_pitch;
    
		if (guid_flg==0)
		{
			if(q>2) Ki_w_pitch =-0.322 ;
			else        Ki_w_pitch *= -0.320;//
		} 
		K_i_integ_acc=0.12*(0.6042) / (q -1.045);



		if(q<2)
		{
			K_w_roll = (0.108 / (q + 0.1));
			K_p_integ_roll = (0.15 / (q + 0.1));
			K_i_integ_roll =  (0.1 / (q + 0.1));}
		
		
		
		
		if((flg_q==1)||(q>10 && flg_q==0))
		{
			K_i_integ_acc = 1.*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc61,NUM_H_Mach,stride);}
			
			
			
		if((q<20&&flg_q == 1))K_w_pitch = 0.3980991000035*(-0.06362*q + 4.241) / (q + 2.03);
		else K_w_pitch = 0.21125*(-0.06362*q + 4.241) / (q + 2.03);//




		K_i_integ_acc = (0.5 / q + 0.004) *0.3;
			if(q>5)			K_p_integ_acc = (-0.18547*q+0.1774)/(q*q-2.167*q+1.464);
		K_p_integ_acc =(-0.263*q + 1.285) / (q + 0.007431);//
		K_w_yaw =1*K_w_pitch;



		if (guid_flg==1)
		{  
			if( flg_q==1&&q>30)	 K_i_integ_acc =(-0.00026*q+1.44)/(q+0.3751)*0.125;// *1.1;//0.8;
			else K_i_integ_acc = (0.3 / q + 0.004) * 0.2265;//else K_i_integ_acc = 1*(0.5 / q + 0.004) * 0.2065;
			K_p_integ_acc = 0.00657*(-0.263*q + 1.285) / (q + 0.007431);//
			K_w_yaw =1*K_w_pitch;}



		if( q>70)
		{
			K_w_pitch *=0.8;}
			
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

   Teta_sat = 4. * (.03 + 0.008 * q);
   Psi_sat = Teta_sat;

   if (q < 15)	Roll_sat = 3. * (0.1396 + 0.03499 * q);
   else			Roll_sat = 3. * (0.6632);

   // --------------angular velocities--------------------------

 if (s_s == 3 || s_s == 4 || s_s == 5) 
  {
    Wx_filter = (1. * Wb(0,0) + 9. * Wx_filter) / 10.;
    Wy_filter = (1. * Wb(1,0) + 20. * Wy_filter) / 21.;
    Wz_filter = (1. * Wb(2,0) + 20. * Wz_filter) / 21.;
  }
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

  if(sepflg && oi_flg==0)//&& gamac_flg==0)
   {
  oi_flg=1;
  out_integ_pitch=0.;
  out_integ_wz=0.;
  
  out_integ_yaw=0.;
  out_integ_wy=0.;
  out_integ_psi=0;
  
  in_integ_pitch = 0.0;

  out_integ_roll=0.;
   }

   // ------------------roll channel-------------------------------------
   du_roll = phim;
   out_integ_roll += K_i_integ_roll * du_roll * Ts;
   du_roll = limit(du_roll, Roll_sat, -Roll_sat);
   if (q < 10. && s_s == 1 && pik_q == 0)out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   else                                  out_integ_roll = limit(out_integ_roll, 0.02, -0.02);
 //  if (s_s == 2||( sepflg ))  out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   du_compensate1 = out_integ_roll + K_p_integ_roll * du_roll; // */
   delac = (-du_compensate1 - wx_compensate);
   // ------------------yaw channel---------------------------------------
   
  if (psic_flg==0 ||(psic_flg==2 && s_s==1) || s_s>2) 
   {
   
    Acc_sat = q;

    if (s_s == 3 || s_s == 5) 
    {
      du_yaw = limit(du_yaw, 5. * d2r, -5. * d2r);
      out_integ_yaw = 0.;
   }
   if (s_s == 6) {
    du_yaw = limit(du_yaw, 2. * Acc_sat, -2. * Acc_sat);
            //out_integ_yaw += du_yaw * Ts ;
       }
   //if (s_s == 6)	du_yaw = limit(du_yaw, du_pitch_limit, -du_pitch_limit);

   out_integ_yaw += K_i_integ_acc * du_yaw * Ts;
   	out_integ_yaw = limit(out_integ_yaw, 0.0835, -0.0835);
  //out_integ_yaw = limit(out_integ_yaw,0.3 / (K_i_integ_acc + 0.0001),-0.3 / (K_i_integ_acc + 0.0001));

		if (pik_q == 1 && s_s <3)	out_integ_wy += wyr * Ts * K_p_integ_teta1 * 1.2;//v15
		else if (s_s == 6)
		{		
			if (guid_flg==1)
			{
				if (q>40 && flg_q==0) out_integ_wy += wyr * Ts * Ki_w_pitch*1.2;
				else out_integ_wy += wyr * Ts * Ki_w_pitch*1.15;
			}
			else
			{
					if (q>40 && flg_q==0) out_integ_wy += wyr * Ts * Ki_w_pitch*1.2;
					else out_integ_wy += wyr * Ts * Ki_w_pitch*1.;
			}
		}
		else	out_integ_wy = 0.;
		
		if (guid_flg==1) out_integ_wy = limit(out_integ_wy, q / 80., -q / 80.);
		else    out_integ_wy = limit(out_integ_wy, q / 40., -q / 40.);
		du_compensate1 = out_integ_yaw + K_p_integ_acc * du_yaw;
		delrc0 = (du_compensate1 - wy_compensate - 1*out_integ_wy);//*
		
   }
   else
   {
		if (q < 10 && pik_q == 0) du_yaw = limit(du_yaw, Psi_sat * 0.01, -Psi_sat * 0.01);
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
      if (q < 10 && pik_q == 0) du_pitch = limit(du_pitch, Teta_sat * 0.1, -Teta_sat * 0.1);
  
       if (pik_q == 1)
	   {
	    if (guid_flg==1)out_integ_wz += wzr * Ts * K_p_integ_teta1 * 2;//1300p3
		else out_integ_wz += wzr * Ts * K_p_integ_teta1 * 0.15;//1300p3
	   }
     
    
      du_pitch = limit(du_pitch, 1.*Teta_sat, -1.*Teta_sat);//1300p3
      in_integ_pitch = limit(du_pitch, 5.*d2r, -5.*d2r);//1300p3
   
      out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
      if (q < 10 && pik_q == 0) out_integ_pitch = limit(out_integ_pitch, 0.05, -0.05);
      else            out_integ_pitch = limit(out_integ_pitch, 0.15, -0.15);
      du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
      delec0 = du_compensate1 - wz_compensate1 - out_integ_wz;
   }
   // ..............................................
   else if (s_s == 2) 
   {
		out_integ_wz += wzr * Ts * K_p_integ_teta1*1.0;//1300p3
		out_integ_wz = limit(out_integ_wz, 2.918*q / 10., -2.918*q / 10.);

		if (sepflg ) {out_integ_wz = 0.0;}//1300p3
		du_pitch = limit(du_pitch, 1.25*Teta_sat, -1.25*Teta_sat);
		in_integ_pitch = limit(du_pitch, Teta_sat, -Teta_sat);
		out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
		if (guid_flg==1) out_integ_pitch = limit(out_integ_pitch, 0.64, -0.64);
		else  out_integ_pitch = limit(out_integ_pitch, 0.14, -0.14);
		du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
		delec0 = du_compensate1 - wz_compensate1 - out_integ_wz; //*/
   }
   else if (s_s == 3 || s_s == 5 || s_s == 6) 
   {

      if (s_s == 3 || s_s == 5) 
	  {
         du_pitch = limit(du_pitch, 5. * d2r, -5. * d2r);
         out_integ_pitch = 0.;
         out_integ_wz = 0.;
      }
      if (s_s == 6)
	  {
        du_pitch = limit(du_pitch, du_pitch_limit, -du_pitch_limit);
      }
      out_integ_pitch += K_i_integ_acc * du_pitch * Ts;
      out_integ_pitch = limit(out_integ_pitch, out_integ_limit, -out_integ_limit);
     
      out_integ_wz += wzr * Ts * Ki_w_pitch;
      out_integ_wz = limit(out_integ_wz, out_integ_w_limit, -out_integ_w_limit);
      du_compensate1 = out_integ_pitch + K_p_integ_acc * du_pitch; 

	  if (guid_flg==1)  delec0 = du_compensate1 - wz_compensate - 1*out_integ_wz ;
      else    delec0 = du_compensate1 - wz_compensate - 0*out_integ_wz ;
   }

   if (s_s == 4)
      delec0 = delrc0 = 0.;
 

   if (sepflg == 1) {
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
   
// if (( s_s == 3)&& q<0.5 )
  //  {
        // delrc0= limit(delrc0, 10. * d2r, -10. * d2r);
     //   }

}

//-----------------------End stages Gains---------------------

//-----------------------End stages Gains---------------------
/////////////////////////////////////////////////////////////////////////////
void Outputs()
{
  //In rear view>>>  1 & 2 are in right side and 3 & 4 are in left side with clockwise order
  //Actuature + is clockwise 
  //Actuature - is anti-clockwise 
//------------------------------------------------
  if ((m_flag == 0) || (m_flag == 1 && s_s > 1)) {
    delec = 0.;
    //delrc = delac = 0.;

  }
   if (m_flag == 0 || m_flag == 1) {
     delrc = delac = 0.;
        }
  //if(StopCtrlCmd && sepflg==0)//&& s_s<3) 
  //if(StopCtrlCmd && (s_s<3 || sepflg2)) 

 

  double lim=24;
  //if(s_s==6 && q>60)  lim = 20;

   double rudder_limit = lim * d2r - (fabs(delec) + fabs(delac));
  
  //   if (s_s == 2) rudder_limit = lim * d2r - 0.4*(fabs(delec) + fabs(delac));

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
    if(q>60)  finlim = 20;
  }
  
  dac[0] =  limit(dac[0],finlim,-finlim);
  dac[1] =  limit(dac[1],finlim,-finlim);
  dac[2] =  limit(dac[2],finlim,-finlim);
  dac[3] =  limit(dac[3],finlim,-finlim);
  
//-------------------------------------
/*  if(t<100. && ((_100hz_counter%10)==0))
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
    Dig[j]=2.0475*(de2di(dac[j])-7191.);                            //without actuator
    vOut[j]=Dig[j]*5./4095.;                            //without actuator
    OutVolt(j,vOut[j]);                             //without actuator
    Dig2[j]=de2di(dac[j]);                            //without actuator
    }
   SendFrame(Dig2,4);//with actuator with d2a 

  if(Exteraflg==1)return; //*/
    

  
return;

}//End of Outputs

float interpol_MH(double m, double a, float mx[11][13])
{
   float h_t[11] = {0., 5.e3, 10.e3, 15.e3, 20.e3, 25.e3, 30.e3, 35.e3, 40.e3, 45.e3, 50.e3};
   float mach_t[13] = {1.5, 3., 4., 5., 6., 7., 8., 9., 10., 11., 12., 13., 14.};

   if (m <= 1.5)  m = 1.5;
   if (m >= 14.)  m = 14.;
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
    //if (t>=1)       //destruct_flg = 1;
    if (s_s ==1)      destruct_flg = 1;
    else          destruct_flg=0;
  }
  else if(destruct_flg==1)
  {   
    //if (t>=10)  
    if(Hme >=5000)      destruct_flg = 2; 
    else          destruct_flg = 1; 
  }
  else if(destruct_flg==2)
  {
    //if (t>=20)  
    if(Xm >=20000)      destruct_flg = 3; 
    else          destruct_flg = 2;
  }       
  else if(destruct_flg>=3)
  {
    //if (t>=80)  
    if(Hme <=15000 && Vym<=0)
    {
      destruct_flg = 4; 
      CWarHead_Cmd=enemyzone;
//      WarHead(CWarHead_Cmd);
    }
    else          
    {
      destruct_flg = 3;
      CWarHead_Cmd=startflight;
//      WarHead(CWarHead_Cmd);
    }
  } 
   
  char str[200];
  sprintf(str," the output is :   %d",destruct_flg);
//  outscreen(1,22,str);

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

double min(double value1, double value2)
{
 return ( (value1 < value2) ? value1 : value2);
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
///////////////////////////////////////////////
//--- Grid axes ---
/*
static const double TBL_Kp[N_QQ][N_MACH] = {
    { 0.0067139139, 0.0048051592, 0.0040320908, 0.0030788659, 0.0023795651, 0.0009591616, 0.0535109746, 0.0535109746 },  // qq=1.0
    { 0.0067139139, 0.0045704301, 0.0039767554, 0.0027686782, 0.0023795651, 0.0010073964, 0.0289001011, 0.0289001011 },  // qq=2.0
    { 0.0065938386, 0.0041602728, 0.0030460602, 0.0027686782, 0.0018027773, 0.0007160555, 0.0178140663, 0.0178140663 },  // qq=3.5
    { 0.0048496093, 0.0038759537, 0.0030788659, 0.0025159652, 0.0015439601, 0.0007160555, 0.0129837407, 0.0129837407 },  // qq=5.0
    { 0.0037476707, 0.0036676918, 0.0024455635, 0.0018718188, 0.0013523127, 0.0007452237, 0.0094311327, 0.0094311327 },  // qq=7.0
    { 0.0033196762, 0.0027723444, 0.0022382752, 0.0018027773, 0.0017138094, 0.0005571109, 0.0054481472, 0.0054481472 },  // qq=10.0
    { 0.0023206997, 0.0025644514, 0.0017533939, 0.0017636244, 0.0010073964, 0.0003469496, 0.0002970357, 0.0036216340 },  // qq=15.0
    { 0.0017533939, 0.0012371152, 0.0012103928, 0.0014641524, 0.0007452237, 0.0008230526, 0.0005042135, 0.0026844488 },  // qq=20.0
    { 0.0013736200, 0.0007860111, 0.0006762465, 0.0005947019, 0.0008369663, 0.0002287861, 0.0001755443, 0.0010635269 },  // qq=30.0
    { 0.0005947019, 0.0003523284, 0.0008369663, 0.0002776061, 0.0002309544, 0.0001752571, 0.0001406311, 0.0005278241 },  // qq=40.0
    { 0.0002276034, 0.0002276034, 0.0003101936, 0.0001842411, 0.0002111390, 0.0001239557, 0.0000855185, 0.0001272916 },  // qq=55.0
    { 0.0002111390, 0.0002111390, 0.0001390963, 0.0001390963, 0.0005823903, 0.0000775880, 0.0000688042, 0.0000407856 },  // qq=70.0
    { 0.0001390963, 0.0001390963, 0.0001052028, 0.0001052028, 0.0000953149, 0.0000723007, 0.0000617899, 0.0000548421 }   // qq=80.0
};

static const double TBL_Ki[N_QQ][N_MACH] = {
    { 0.0026855656, 0.0019220637, 0.0016128363, 0.0015372762, 0.0009943052, 0.0004287356, 0.0214043899, 0.0214043899 },  // qq=1.0
    { 0.0026855656, 0.0018281721, 0.0015907022, 0.0013106701, 0.0009943052, 0.0004284693, 0.0115600404, 0.0115600404 },  // qq=2.0
    { 0.0026375354, 0.0016641091, 0.0015071074, 0.0013106701, 0.0008687067, 0.0003229402, 0.0071256265, 0.0071256265 },  // qq=3.5
    { 0.0019398437, 0.0016195736, 0.0015372762, 0.0010126565, 0.0007205515, 0.0003229402, 0.0051934963, 0.0051934963 },  // qq=5.0
    { 0.0015820320, 0.0014884684, 0.0012558391, 0.0009612113, 0.0005906991, 0.0002999467, 0.0037724531, 0.0037724531 },  // qq=7.0
    { 0.0014293895, 0.0013666280, 0.0008958695, 0.0008687067, 0.0006855237, 0.0002273258, 0.0021792589, 0.0021792589 },  // qq=10.0
    { 0.0009314654, 0.0010257806, 0.0007013576, 0.0007054498, 0.0004284693, 0.0001419529, 0.0001282080, 0.0014486536 },  // qq=15.0
    { 0.0007013576, 0.0005248635, 0.0005422506, 0.0005856610, 0.0002999467, 0.0003292210, 0.0002382108, 0.0010737795 },  // qq=20.0
    { 0.0005494480, 0.0003489571, 0.0002847472, 0.0002378808, 0.0003347865, 0.0000915145, 0.0000716298, 0.0004557061 },  // qq=30.0
    { 0.0002378808, 0.0001409314, 0.0003347865, 0.0001135813, 0.0000923818, 0.0000701029, 0.0000562524, 0.0002442862 },  // qq=40.0
    { 0.0000910414, 0.0000910414, 0.0001486019, 0.0000736964, 0.0000928772, 0.0000495823, 0.0000342074, 0.0000509166 },  // qq=55.0
    { 0.0000928772, 0.0000928772, 0.0000561405, 0.0000561405, 0.0003226358, 0.0000310352, 0.0000275217, 0.0000163142 },  // qq=70.0
    { 0.0000561405, 0.0000561405, 0.0000420811, 0.0000420811, 0.0000381260, 0.0000289203, 0.0000247160, 0.0000225587 }   // qq=80.0
};

static const double TBL_Kw[N_QQ][N_MACH] = {
    { 0.14924147, 0.16626662, 0.12831535, 0.15395455, 0.10618667, 0.09974753, 0.58337706, 0.58337706 },  // qq=1.0
    { 0.14924147, 0.16716301, 0.12698207, 0.13565552, 0.10618667, 0.09459578, 0.43287064, 0.43287064 },  // qq=2.0
    { 0.14538655, 0.16776731, 0.16101736, 0.13565552, 0.12195942, 0.09704364, 0.33933676, 0.33933676 },  // qq=3.5
    { 0.13971052, 0.16126992, 0.15395455, 0.11065000, 0.11954946, 0.09704364, 0.28897012, 0.28897012 },  // qq=5.0
    { 0.16895579, 0.13743979, 0.14570558, 0.13764740, 0.11517638, 0.08722631, 0.24523439, 0.24523439 },  // qq=7.0
    { 0.14616772, 0.14196921, 0.10760602, 0.12195942, 0.08530976, 0.08674957, 0.21835576, 0.21835576 },  // qq=10.0
    { 0.10850101, 0.10096729, 0.10082925, 0.09248284, 0.09459578, 0.07804279, 0.07392705, 0.17776162 },  // qq=15.0
    { 0.10082925, 0.11171381, 0.10722610, 0.08195345, 0.08722631, 0.07289449, 0.08012061, 0.15247154 },  // qq=20.0
    { 0.08042176, 0.09654909, 0.09052395, 0.08566057, 0.07310505, 0.05703446, 0.06006457, 0.11620000 },  // qq=30.0
    { 0.08566057, 0.06821319, 0.07310505, 0.07153536, 0.05718694, 0.05094781, 0.04607433, 0.09361598 },  // qq=40.0
    { 0.05700755, 0.05700755, 0.07662780, 0.05186295, 0.06557243, 0.04319800, 0.03591205, 0.04604144 },  // qq=55.0
    { 0.06557243, 0.06557243, 0.05340259, 0.05340259, 0.07985046, 0.03406002, 0.03239565, 0.02514798 },  // qq=70.0
    { 0.05340259, 0.05340259, 0.03987715, 0.03987715, 0.03778571, 0.03307973, 0.03091919, 0.03054182 }   // qq=80.0
};

static const double TBL_Kiw[N_QQ][N_MACH] = {
    { 0.01492415, 0.01662666, 0.01283153, 0.01539546, 0.01061867, 0.00997475, 0.05833771, 0.05833771 },  // qq=1.0
    { 0.01492415, 0.01671630, 0.01269821, 0.01356555, 0.01061867, 0.00945958, 0.04328706, 0.04328706 },  // qq=2.0
    { 0.01453865, 0.01677673, 0.01610174, 0.01356555, 0.01219594, 0.00970436, 0.03393368, 0.03393368 },  // qq=3.5
    { 0.01397105, 0.01612699, 0.01539546, 0.01106500, 0.01195495, 0.00970436, 0.02889701, 0.02889701 },  // qq=5.0
    { 0.01689558, 0.01374398, 0.01457056, 0.01376474, 0.01151764, 0.00872263, 0.02452344, 0.02452344 },  // qq=7.0
    { 0.01461677, 0.01419692, 0.01076060, 0.01219594, 0.00853098, 0.00867496, 0.02183558, 0.02183558 },  // qq=10.0
    { 0.01085010, 0.01009673, 0.01008292, 0.00924828, 0.00945958, 0.00780428, 0.00739271, 0.01777616 },  // qq=15.0
    { 0.01008292, 0.01117138, 0.01072261, 0.00819534, 0.00872263, 0.00728945, 0.00801206, 0.01524715 },  // qq=20.0
    { 0.00804218, 0.00965491, 0.00905239, 0.00856606, 0.00731051, 0.00570345, 0.00600646, 0.01162000 },  // qq=30.0
    { 0.00856606, 0.00682132, 0.00731051, 0.00715354, 0.00571869, 0.00509478, 0.00460743, 0.00936160 },  // qq=40.0
    { 0.00570076, 0.00570076, 0.00766278, 0.00518629, 0.00655724, 0.00431980, 0.00359121, 0.00460414 },  // qq=55.0
    { 0.00655724, 0.00655724, 0.00534026, 0.00534026, 0.00798505, 0.00340600, 0.00323957, 0.00251480 },  // qq=70.0
    { 0.00534026, 0.00534026, 0.00398771, 0.00398771, 0.00377857, 0.00330797, 0.00309192, 0.00305418 }   // qq=80.0
};

//--- Bilinear interpolation ---
static double interp2d(const double tbl[N_QQ][N_MACH], double qq, double mach1)
{
    // Clamp to grid bounds
    qq   = max(QQ_AXIS[0],   min(QQ_AXIS[N_QQ-1],     qq));
    mach1 = max(MACH_AXIS[0], min(MACH_AXIS[N_MACH-1], mach1));

    // Find qq bracket
    int iq = 0;
    for (int i = 0; i < N_QQ - 1; i++) {
        if (qq >= QQ_AXIS[i] && qq <= QQ_AXIS[i+1]) { iq = i; break; }
        if (i == N_QQ - 2) iq = i;
    }

    // Find Mach bracket
    int im = 0;
    for (int i = 0; i < N_MACH - 1; i++) {
        if (mach1 >= MACH_AXIS[i] && mach1 <= MACH_AXIS[i+1]) { im = i; break; }
        if (i == N_MACH - 2) im = i;
    }

    // Normalized coordinates [0,1]
    double dq = QQ_AXIS[iq+1] - QQ_AXIS[iq];
    double dm = MACH_AXIS[im+1] - MACH_AXIS[im];
    double tq = (dq > 1e-12) ? (qq - QQ_AXIS[iq]) / dq : 0.0;
    double tm = (dm > 1e-12) ? (mach1 - MACH_AXIS[im]) / dm : 0.0;
    tq = max(0.0, min(1.0, tq));
    tm = max(0.0, min(1.0, tm));

    // Bilinear interpolation
    double v00 = tbl[iq  ][im  ];
    double v10 = tbl[iq+1][im  ];
    double v01 = tbl[iq  ][im+1];
    double v11 = tbl[iq+1][im+1];

    return (1-tq)*(1-tm)*v00 + tq*(1-tm)*v10 + (1-tq)*tm*v01 + tq*tm*v11;
}

//--- Main API ---
static GainSet get_gains(double qq, double mach1)
{
    GainSet g;
    g.K_p_integ_accI = interp2d(TBL_Kp,  qq, mach1);
    g.K_i_integ_accI = interp2d(TBL_Ki,  qq, mach1);
    g.K_w_pitchI     = interp2d(TBL_Kw,  qq, mach1);
    g.Ki_w_pitchI    = interp2d(TBL_Kiw, qq, mach1);
    return g;
}

//*/
///////////////////////////////////////////////////////
/*


//-----------------
#include"stdafx.h"
#include "m273n.h"
#include "aplt.h"


#include "guidance.h"

#include "K_ACC9.h"
#include "K_ACC61.h"
#include "K_ACC7.h"
#include "ACC_V8.h"
//#include "PSI_V51.H"
#include "PSI_V52.H"
#include "PSI_V6.H"
#include "PSI_V7.H"

#include "HGV_V1.H"
#include "qCond_V4.H"
//#include <cmath>
//#include <algorithm>

//#include "PSI_V52.H"
//#include "PSI_V6.H"

//-------------------------
extern int ign2_cmd;
int const H_n = 11;//3.;//2.;//11;
int const q_n = 11;
int const M_n = 13;
double q_table[q_n] ={ 0.3,7.,14.,21.,28.,35.,42.,49.,56.,63.,70} ;
double H_table[H_n] ={ 0.0, 5000.0, 10000.0, 15000.0, 20000.0, 25000.0, 30000.0, 35000.0, 40000.0,45000.0, 50000.0 } ;
double Mach_table[M_n] = { 0.5, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.0 };
unsigned int NUM_H_Mach[2]= { H_n-1, M_n-1 };
/////////////////////////////////////////
static const int N_QQ   = 13;
static const int N_MACH = 8;

static const double QQ_AXIS[N_QQ] = {
    1.0000, 2.0000, 3.5000, 5.0000, 7.0000, 10.0000, 15.0000, 20.0000, 30.0000, 40.0000, 55.0000, 70.0000, 80.0000
};

static const double MACH_AXIS[N_MACH] = {
    0.7000, 1.0000, 1.5000, 2.0000, 3.0000, 5.0000, 7.0000, 11.0000
};

struct GainSet {
    double K_p_integ_accI;
    double K_i_integ_accI;
    double K_w_pitchI;
    double Ki_w_pitchI;
};
static GainSet get_gains(double qq, double mach1);
/////////////////////////////////////////
int stride =H_n;
double look2_binlxpw(double _hm, double _Mach,double H_tab[],double Mach_tab[],
  float  table[],unsigned int NU_H_M[],unsigned int stride);
double gains_interpols(double x,int size,float  qMat[],float  gainsMat[]);
  
float interpol_MH(double m, double a, float mx[11][13]);
//-----------------------------
double finlim1;
int cmdFed;
void  SendFrame(unsigned int [],int);
//void SendFrame(unsigned int *,int);
//int  de2di(double t);

int SDmode1=0,SDmode2=0,SDmode3=0,SDmode4=0,SDmode5=0,TVC_sf=0;

extern float vOut[6];
extern unsigned int Dig[6];
extern unsigned int Dig2[6];
extern mat3x1 Aff;
double delec0, delrc0;
double x1_old=0., z1_old=0., y1_old=0.,t_stv0=0.;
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
double K_w_pitch22,K_i_integ_teta22,K_p_integ_teta22,K_p_integ_teta0,K_w_yaw22,K_w_yaw33;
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
int first_stage_8 = 0, tvc_flg = 1;
double euler_d[3] = {10, 70., 0.};
double lambda_;
int flg_s8 = 0;
int flg_sign_s8 = 0;
double psi_command, teta_command;
double t_s8;
double rng_tvc, qold, defq = 0, del_tvc = 0;
double a_tab[3], tab_b[3];
double du_gama_lmt=0.2,out_integ_gama_lmt=0.4;
double K_w_psi,K_p_integ_psi,K_i_integ_psi;

/////////////////////////////////////////////////////////////////////////////
/////////////////////////////////////////////////////////////////////////////
//   This routine calculates the dynamic pressure.
void DynPress()
{
  double      rhot2,rhot3,rhot1;
  double    para1_1=1.450427886e-4 ;
  double    para2_1=13.99548426;
  double    para1_2=1.672038698e-4;
  double    para2_2=13.90685586;
  double    para1_3=2.2792106e-4;
  double    para2_3=13.238985471+.003;

  if(Hme<4000)    rhot1=(para2_1+Hme*para1_1);
  else if(Hme<11.e3)  rhot1=(para2_2+Hme*para1_2);
  else            rhot1=(para2_3+Hme*para1_3);
  rhot2=floor(rhot1);
  rhot3=rhot1-rhot2;
  rhot3=pow(2,rhot3)*pow(2,rhot2);
// Find the dynamic pressure .
  q_new=Vm_t_2/rhot3;
  
   if (s_s > 5. && q_new < q_old)	q_cunter++;
   else								q_cunter = 0.;

   if (q_cunter > 3. && flg_q == 0) 
   {
      flg_q = 1;
      q_max = q_new;
   }

   if (s_s < 3 && q_new < q_old)	q_cunter1++;
   else								q_cunter1 = 0.;

	if (100 < q_cunter1) q_cunter1 = 100;
	if (100 < q_cunter) q_cunter = 100;

   if ( q_cunter1 > 5. && pik_q == 0)
      pik_q = 1;

   q_old = q_new;

   q = q_new;


}//End of DynPress
 void PilotGain(void) 
 {
   DynPress();


   if (q <= 0.001)				q = 0.001;
   if ((s_s < 2) && (q < 0.03))	q = 0.03;

    mach330 = Vm_t / 330.; // mach;//in oc mach isn't modeling

	out_integ_limit=0.35;
	out_integ_w_limit=q/40.;
	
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
if(s_s == 1 )//||s_s == 2) 
{
             double PsoVar[11] ={1.19888,   1.96301, 0.729759,  0.86838,   2.41807,  1.14524,   1.3611,  1.04705,  2.13715,  1.18382,};
		if(pik_q == 0)		
		{
			 if (q < 16.) 
			{

				K_w_roll =  0.576* (0.015 * q + 1.024) / (q + 0.0);
				K_p_integ_roll=( -0.0002884 *q*q*q + 0.5219*q*q + -2.197*q + 13.58) /(q*q*q + -12.75*q*q + 95.65*q + -14.34);
	  		    K_p_integ_roll = 0.5*0.9 * (0.0687 * q + 3.0) / (q + 0.0);
				K_i_integ_roll = 0.8 * (0.094 * q + 0.58) / (q + 0.0);

				K_w_pitch1 =0.0902* 1.18382*1.10638*(1.5 / q + 0.125)* 0.84;///AND HER 
				K_p_integ_teta1 = 0.5195408*(4.5 / q + 0.35 );//* 0.605;//;// HER
				K_i_integ_teta=0.0002*2.9*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);//her

				K_w_yaw =0.482* K_w_pitch1;
				K_p_integ_acc =0.05214*(0.5 / q);
				K_i_integ_acc =0.0210889*(1.0 / q)*0.23;
			   K_w_pitch1 = 1.08382*0.1*1.55*(1.5 / q + 0.125)* 0.84;
			  
			
				
///////////////////////////////////////////////////////////////////////////////////////////////////////////
	  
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
				k_ramp =0.00851* ramp(t_q_p00, t_q_p00 + 3.0, t, 1);
				 // if(q>40){
				   K_p_integ_teta1 = 0.65093452*K_p_integ_teta00*0.75;// * (1. - k_ramp) + k_ramp * 40. / (q);
				   K_w_pitch1 = 0.4642236*(1.5 / q + 0.125)* 1.2;             
				   K_i_integ_teta=1.55*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);
				 // else {
				  // K_p_integ_teta1 = 0.6*K_p_integ_teta00*0.75;// * (1. - k_ramp) + k_ramp * 40. / (q);
				  // K_w_pitch1 = 0.658*(1.5 / q + 0.125)* 1.2;             
				  // K_i_integ_teta=1.8*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);
				 // //if (q > 48.3) K_p_integ_teta1 = 0.5*K_p_integ_teta00*0.75;// * (1. - k_ramp) + k_ramp * 40. / (q);
				 // K_p_integ_teta1 = 0.8*K_p_integ_teta00*0.75;// * (1. - k_ramp) + k_ramp * 40. / (q);
				 // K_w_pitch1 = 0.5*(1.5 / q + 0.125)* 1.2;             
				 // K_i_integ_teta=1.8*(0.00164*q*q*q + -0.1727*q*q + 7.351*q + 7.19) / (q +  52.74);

				K_w_roll = 0.1*1.96301*1.05983*(0.5 / q);
		        K_p_integ_roll =0.019*(1.62 / q);// fcu 1.2    1.262
		        K_i_integ_roll = 0.130*(0.15 / q);
			    
				
				if (q>45){
				K_p_integ_acc =1.7427*(0.5 / q)*0.21;	
				K_i_integ_acc = 1.989*(1.0 / q)*0.123;}
				else{
				K_p_integ_acc =0.7428*(0.5 / q)*0.21;	
				K_i_integ_acc = 0.01889*(1.0 / q)*0.123;}   
			  	K_w_yaw = 1*1.3* K_w_pitch1;

		        if (q>16 && q< 57.) K_w_yaw = 1*0.903* K_w_pitch1;
				
		
				   
			      
      
				
//////////////////////////////////////////////////////////////////			   
			   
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
		
		
////////////////////////////////////////////////////////////////////////////////////
		  else
		{

         k_ramp = ramp(t_q_p0, t_q_p0 + 3.0, t, 1);

         K_w_pitch1 =K_w_pitch11 *2.19356;// (1. - k_ramp) + k_ramp * 3.5 * 7. / (q);
         K_i_integ_teta = K_i_integ_teta11 *0.98;// (1. - k_ramp) + k_ramp * 100. / (q);
         K_p_integ_teta1 = K_p_integ_teta11 *1.04;// (1. - k_ramp) + k_ramp * 30. * 3. / (q);

////////////////////////////////////////////yaw////////////////////////////////////////////////////////

         K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 10. / q;
         K_i_integ_acc = K_i_integ_acc11 * (1. - k_ramp) + k_ramp * 4.1 / q;
         K_p_integ_acc = K_p_integ_acc11 *1;// (1. - k_ramp) + k_ramp * 2.4 / q;
     //	K_i_integ_acc = 0.2889*(1.0 / q)*1.23;
          K_w_roll = 0.1*1.96301*1.05983*(0.5 / q);
		K_p_integ_roll =0.019*(1.62 / q);// fcu 1.2    1.262
		K_i_integ_roll = 0.130*(0.15 / q);
        
		if (q>50&&q < 55.)	     K_i_integ_acc = K_i_integ_acc11 ;//* (1. - k_ramp) + k_ramp * 4.1 / q;
//	K_w_yaw =  0.20/q; 
if (q>50)	K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 15. / q;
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
//	K_i_integ_teta *=2.3;
   }
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   /*K_p_integ_teta1 =  0.00523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		    K_i_integ_teta =0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			K_p_integ_teta1 *= 1;
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage2 Gains-----------------------------   
   else if (s_s == 2) 
   {
	k_ramp =0.21* ramp(t_q_p1, t_q_p1 + 1., t, 1);
//-----------------------------------roll-----------------------------------------	
		
		
		  if (q>49){
			   
			  K_w_roll =0.271*(0.5 / q);
			  K_p_integ_roll =0.032*(1.62 / q);// fcu 1.2    1.262
			  K_i_integ_roll = 0.135*(0.15 / q);
			  
			  K_p_integ_teta1 = 0.00523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		      K_i_integ_teta  = 0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			  K_w_pitch1      = 0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
   		      
		
	          K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 15. / q;
  		      K_p_integ_acc =0.2580*(-0.1551*q + 11.31) / (q*q + -4.458*q + 33.71);
		      if(q<2.6 )    K_i_integ_acc=0.00171*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//
		      else 
	 	      { K_i_integ_acc=0.57*0.571*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//TE THE PROPLEM
		      }  
		      K_p_integ_acc = K_p_integ_acc11 *1;// (1. - k_ramp) + k_ramp * 2.4 / q;
		      }
		  else{
     		K_w_roll =0.271*(0.5 / q);
			K_p_integ_roll =0.032*(1.62 / q);// fcu 1.2    1.262
			K_i_integ_roll = 0.135*(0.15 / q);
//------------------------------------pitch---------------------------------------
			// if (q>30){
			    // K_p_integ_teta1 =  0.00523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		        // K_i_integ_teta =0.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
			// K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);}
            // else {
				// K_p_integ_teta1 =  0.6523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		        // K_i_integ_teta =3.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
		 	    // K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			// }
			
			K_p_integ_teta1 =  0.0523*(4.5 / q + 0.35 )* 1;//* 0.605;//;//
		    K_i_integ_teta =3.585*(4.0 / q + 0.1) ;//* 5.5;//* 3.5;//;
		 	K_w_pitch1 =0.15*K_w_pitch11 * (1. - k_ramp) + k_ramp * 1.5 * 25. / (q);
			
//----------------------------------yaw---------------------------------------------
            if(q>25) {K_w_yaw = 1.2*K_w_yaw11* (1. - k_ramp) + k_ramp * 1.5 * 15. / q;}
			else {
		    K_w_yaw = K_w_yaw11 * (1. - k_ramp) + k_ramp * 1.5 * 15. / q;}
  		    K_p_integ_acc =0.2580*(-0.1551*q + 11.31) / (q*q + -4.458*q + 33.71);
		    if(q<2.6 )    K_i_integ_acc=0.00171*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//
		    else 
	 	    {K_i_integ_acc=0.57*0.571*(0.001395*q*q + -0.1079*q +  4.807) / (q + 9.728);//TE THE PROPLEM
			}
			if (q>25) {K_p_integ_acc = K_p_integ_acc11 *2.205;}
			else{
		    K_p_integ_acc = K_p_integ_acc11 *1.205;}// (1. - k_ramp) + k_ramp * 2.4 / q;
		  }


//-----------------------------------------------------------------------------------
		if (q>25){ K_i_integ_acc = 0.1889*(1.0 / q)*1.24;}
		else{K_i_integ_acc = 0.1889*(1.0 / q)*1.24;}
        t_q_p2 = t;
		k_ramp = 0.0;
		K_p_integ_acc33 = K_p_integ_acc;
		K_i_integ_acc33 = K_i_integ_acc;
		K_p_integ_roll33 = K_p_integ_roll;
		K_i_integ_roll33 = K_i_integ_roll;
		K_w_pitch33 =1* K_w_pitch1;
		K_w_roll33 = K_w_roll;//

   }
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage3 Gains-----------------------------   
   else if (s_s == 3) 
   {
	   	k_ramp = ramp(t_q_p2, t_q_p2 + 1.0, t, 1);

		K_w_roll = (1.0 - k_ramp) * K_w_roll33 + (k_ramp * 0.1) / (q + 0.01);
		K_p_integ_roll =(1.0 - k_ramp) * K_p_integ_roll33 + (k_ramp * 0.12 * 0.19 * 0.5) / (q + 0.1);
		K_i_integ_roll =(1.0 - k_ramp) * K_i_integ_roll33 + (k_ramp * 0.12 * 0.25) / (q + 3.0);
		K_w_pitch = 0.0*(1.0 - k_ramp) * K_w_pitch33 +(k_ramp * 1.5 * 0.2) / q ;
	  
		K_w_pitch = (1 * 0.5 * 0.2) / q ;//ocv14

		if (q>0.7)
		{
			if (guid_flg==0)  K_w_pitch*=3.5;
			else if (q>1.5) K_w_pitch*=8.5;
			else  K_w_pitch*=5.5;
		}
		K_i_integ_acc = 0.0;
		K_p_integ_acc = 0.0;
		if (guid_flg==1)
		{ 
			Ki_w_pitch =0;
			K_p_integ_acc = 0.003 / q;
		}		
		K_w_yaw = 0.5*K_w_pitch;
	 
		K_w_roll44 = K_w_roll;
		K_p_integ_roll44 = K_p_integ_roll;
		K_i_integ_roll44 = K_i_integ_roll;
		K_w_pitch44 = K_w_pitch;

      t_q_p3 = t;
      k_ramp = 0.;
	  
   }
   
   
   
   
   
   
   
   
   
   
   
   
   
 




// ----------------------------stage4 Gains----------------------------- 
   else if (s_s == 4) 
   {
		k_ramp = ramp(t_q_p2, t_q_p2 + 1.0, t, 1);

		K_w_roll = (1.0 - k_ramp) * K_w_roll33 + (k_ramp * 0.1) / (q + 0.01);
		K_p_integ_roll =(1.0 - k_ramp) * K_p_integ_roll33 + (k_ramp * 0.2 * 0.9 * 0.5) / (q + 0.1);
		K_i_integ_roll =(1.0 - k_ramp) * K_i_integ_roll33 + (k_ramp *0.2 * 0.25) / (q + 3.0);
		K_w_pitch = 1.*(1.0 - k_ramp) * K_w_pitch33 +(k_ramp * 1.5 * 0.2) / q ;//ocv14
		if (guid_flg==1) K_w_roll = 0.18 / (q + 0.1);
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
   
   
   
   
   
   
   
   
   
   
   
   
   
   
   
  // ----------------------------stage5 Gains----------------------------- 
   else if (s_s == 5.) 
   {
		k_ramp = ramp(t_q_p4, t_q_p4 + 3.0, t, 1);
		K_w_roll = (0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1));
		K_p_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.25 / (q + 0.1);
		K_i_integ_roll = 0. * (1. - k_ramp) + k_ramp * 0.15 / (q + 0.1);
		K_w_pitch = 0. * (1. - k_ramp) + k_ramp * .4 / (q);
		if (K_w_pitch > 30.)
		 K_w_pitch = 30.;

		K_i_integ_acc = 0.;
		K_p_integ_acc = 0.;

		//---------------
		if (guid_flg==0)    K_w_roll = 0.0798 / (q + 0.1);
		else K_w_roll = 0.18 / (q + 0.1);
		K_p_integ_roll = 0.109 / (q + 0.1);
		K_i_integ_roll =  0.01 / (q + 0.1);

		K_w_pitch = 0.4 / q;
		if (20.0 < K_w_pitch) K_w_pitch = 20.0;

		K_w_yaw = K_w_pitch;


		K_w_roll55 = K_w_roll;
		K_p_integ_roll55 = K_p_integ_roll;
		K_i_integ_roll55 = K_i_integ_roll;
		K_w_pitch55 = K_w_pitch;

		t_q_p5 = t;
		k_ramp = 0.;

   }
   
   
   
   
   
   
   
   
   
   
   
   
// ----------------------------stage6 Gains-----------------------------
   else if (s_s == 6.) 
   {
		k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);

		out_integ_limit=0.35;
		out_integ_w_limit=q/40.;
		du_pitch_limit=2. * q;//
		K_p_integ_acc = 0.;
	 
    K_w_roll = (0.064/ q);
  if (flg_q == 1)  K_p_integ_roll =(0.0018671364/ q);
  else if (flg_q == 0&&q>80)  K_p_integ_roll =(0.00038671364/ q);
		else K_p_integ_roll = (0.254123*0.5 / q); 
		K_i_integ_roll = (0.0538499/ q);//

//============================  HGV =======================
  
    k_ramp = ramp(t_q_p5, t_q_p5 + 2.0, t, 1);
    
   // K_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_w_acc61,NUM_H_Mach,stride);//
    K_i_integ_acc = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc61,NUM_H_Mach,stride);//
    Ki_w_pitch = 1*look2_binlxpw(Hme, mach330,H_table,Mach_table,ki_w_acc6,NUM_H_Mach,stride);//
   // K_w_yaw = K_w_pitch;
    
		if (guid_flg==0)
		{
			if(q>2) Ki_w_pitch =-0.322 ;
			else        Ki_w_pitch *= -0.320;//
		} 
		K_i_integ_acc=0.12*(0.6042) / (q -1.045);



		if(q<2)
		{
			K_w_roll = (0.108 / (q + 0.1));
			K_p_integ_roll = (0.15 / (q + 0.1));
			K_i_integ_roll =  (0.1 / (q + 0.1));}
		
		
		
		
		if((flg_q==1)||(q>10 && flg_q==0))
		{
			K_i_integ_acc = 1.*look2_binlxpw(Hme, mach330,H_table,Mach_table,k_i_acc61,NUM_H_Mach,stride);}
			
			
			
		if((q<20&&flg_q == 1))K_w_pitch = 0.3980991000035*(-0.06362*q + 4.241) / (q + 2.03);
		else K_w_pitch = 0.21125*(-0.06362*q + 4.241) / (q + 2.03);//




		K_i_integ_acc = (0.5 / q + 0.004) *0.3;
			if(q>5)			K_p_integ_acc = (-0.18547*q+0.1774)/(q*q-2.167*q+1.464);
		K_p_integ_acc =(-0.263*q + 1.285) / (q + 0.007431);//
		K_w_yaw =1*K_w_pitch;



		if (guid_flg==1)
		{  
			if( flg_q==1&&q>30)	 K_i_integ_acc =(-0.00026*q+1.44)/(q+0.3751)*0.125;// *1.1;//0.8;
			else K_i_integ_acc = (0.3 / q + 0.004) * 0.2265;//else K_i_integ_acc = 1*(0.5 / q + 0.004) * 0.2065;
			K_p_integ_acc = 0.00657*(-0.263*q + 1.285) / (q + 0.007431);//
			K_w_yaw =1*K_w_pitch;}



		if( q>70)
		{
			K_w_pitch *=0.8;}
			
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

   Teta_sat = 4. * (.03 + 0.008 * q);
   Psi_sat = Teta_sat;

   if (q < 15)	Roll_sat = 3. * (0.1396 + 0.03499 * q);
   else			Roll_sat = 3. * (0.6632);

   // --------------angular velocities--------------------------

 if (s_s == 3 || s_s == 4 || s_s == 5) 
  {
    Wx_filter = (1. * Wb(0,0) + 9. * Wx_filter) / 10.;
    Wy_filter = (1. * Wb(1,0) + 20. * Wy_filter) / 21.;
    Wz_filter = (1. * Wb(2,0) + 20. * Wz_filter) / 21.;
  }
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

  if(sepflg && oi_flg==0)//&& gamac_flg==0)
   {
  oi_flg=1;
  out_integ_pitch=0.;
  out_integ_wz=0.;
  
  out_integ_yaw=0.;
  out_integ_wy=0.;
  out_integ_psi=0;
  
  in_integ_pitch = 0.0;

  out_integ_roll=0.;
   }

   // ------------------roll channel-------------------------------------
   du_roll = phim;
   out_integ_roll += K_i_integ_roll * du_roll * Ts;
   du_roll = limit(du_roll, Roll_sat, -Roll_sat);
   if (q < 10. && s_s == 1 && pik_q == 0)out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   else                                  out_integ_roll = limit(out_integ_roll, 0.02, -0.02);
 //  if (s_s == 2||( sepflg ))  out_integ_roll = limit(out_integ_roll, 0.01, -0.01);
   du_compensate1 = out_integ_roll + K_p_integ_roll * du_roll; // 
   delac = (-du_compensate1 - wx_compensate);
   // ------------------yaw channel---------------------------------------
   
  if (psic_flg==0 ||(psic_flg==2 && s_s==1) || s_s>2) 
   {
   
    Acc_sat = q;

    if (s_s == 3 || s_s == 5) 
    {
      du_yaw = limit(du_yaw, 5. * d2r, -5. * d2r);
      out_integ_yaw = 0.;
   }
   if (s_s == 6) {
    du_yaw = limit(du_yaw, 2. * Acc_sat, -2. * Acc_sat);
            //out_integ_yaw += du_yaw * Ts ;
       }
   //if (s_s == 6)	du_yaw = limit(du_yaw, du_pitch_limit, -du_pitch_limit);

   out_integ_yaw += K_i_integ_acc * du_yaw * Ts;
   	out_integ_yaw = limit(out_integ_yaw, 0.0835, -0.0835);
  //out_integ_yaw = limit(out_integ_yaw,0.3 / (K_i_integ_acc + 0.0001),-0.3 / (K_i_integ_acc + 0.0001));

		if (pik_q == 1 && s_s <3)	out_integ_wy += wyr * Ts * K_p_integ_teta1 * 1.2;//v15
		else if (s_s == 6)
		{		
			if (guid_flg==1)
			{
				if (q>40 && flg_q==0) out_integ_wy += wyr * Ts * Ki_w_pitch*1.2;
				else out_integ_wy += wyr * Ts * Ki_w_pitch*1.15;
			}
			else
			{
					if (q>40 && flg_q==0) out_integ_wy += wyr * Ts * Ki_w_pitch*1.2;
					else out_integ_wy += wyr * Ts * Ki_w_pitch*1.;
			}
		}
		else	out_integ_wy = 0.;
		
		if (guid_flg==1) out_integ_wy = limit(out_integ_wy, q / 80., -q / 80.);
		else    out_integ_wy = limit(out_integ_wy, q / 40., -q / 40.);
		du_compensate1 = out_integ_yaw + K_p_integ_acc * du_yaw;
		delrc0 = (du_compensate1 - wy_compensate - 1*out_integ_wy);//*
		
   }
   else
   {
		if (q < 10 && pik_q == 0) du_yaw = limit(du_yaw, Psi_sat * 0.01, -Psi_sat * 0.01);
		out_integ_wy += wyr * Ts * K_p_integ_psi * 3.;
		out_integ_wy = limit(out_integ_wy, out_integ_wy_limit, -out_integ_wy_limit);
		du_yaw = limit(du_yaw, du_psi_limit, -du_psi_limit);
		in_integ_yaw = limit(du_yaw, in_integ_psi_limit, -in_integ_psi_limit);
		out_integ_psi += K_i_integ_psi * in_integ_yaw * Ts;
		out_integ_psi = limit(out_integ_psi, out_integ_psi_limit, -out_integ_psi_limit);
		du_compensate1 = out_integ_psi + K_p_integ_psi * du_yaw;
		delrc0 = du_compensate1 - wy_compensate1 - out_integ_wy;//
   }

   // --------------------pitch channel---------------------------------
   if (s_s == 1 )//|| s_s == 2) 
   {
      if (q < 10 && pik_q == 0) du_pitch = limit(du_pitch, Teta_sat * 0.1, -Teta_sat * 0.1);
  
       if (pik_q == 1)
	   {
	    if (guid_flg==1)out_integ_wz += wzr * Ts * K_p_integ_teta1 * 2;//1300p3
		else out_integ_wz += wzr * Ts * K_p_integ_teta1 * 0.15;//1300p3
	   }
     
    
      du_pitch = limit(du_pitch, 1.*Teta_sat, -1.*Teta_sat);//1300p3
      in_integ_pitch = limit(du_pitch, 5.*d2r, -5.*d2r);//1300p3
   
      out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
      if (q < 10 && pik_q == 0) out_integ_pitch = limit(out_integ_pitch, 0.05, -0.05);
      else            out_integ_pitch = limit(out_integ_pitch, 0.15, -0.15);
      du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
      delec0 = du_compensate1 - wz_compensate1 - out_integ_wz;
   }
   // ..............................................
   else if (s_s == 2) 
   {
		out_integ_wz += wzr * Ts * K_p_integ_teta1*1.0;//1300p3
		out_integ_wz = limit(out_integ_wz, 2.918*q / 10., -2.918*q / 10.);

		if (sepflg ) {out_integ_wz = 0.0;}//1300p3
		du_pitch = limit(du_pitch, 1.25*Teta_sat, -1.25*Teta_sat);
		in_integ_pitch = limit(du_pitch, Teta_sat, -Teta_sat);
		out_integ_pitch += K_i_integ_teta * in_integ_pitch * Ts;
		if (guid_flg==1) out_integ_pitch = limit(out_integ_pitch, 0.64, -0.64);
		else  out_integ_pitch = limit(out_integ_pitch, 0.14, -0.14);
		du_compensate1 = out_integ_pitch + K_p_integ_teta1 * du_pitch;
		delec0 = du_compensate1 - wz_compensate1 - out_integ_wz; //
   }
   else if (s_s == 3 || s_s == 5 || s_s == 6) 
   {

      if (s_s == 3 || s_s == 5) 
	  {
         du_pitch = limit(du_pitch, 5. * d2r, -5. * d2r);
         out_integ_pitch = 0.;
         out_integ_wz = 0.;
      }
      if (s_s == 6)
	  {
        du_pitch = limit(du_pitch, du_pitch_limit, -du_pitch_limit);
      }
      out_integ_pitch += K_i_integ_acc * du_pitch * Ts;
      out_integ_pitch = limit(out_integ_pitch, out_integ_limit, -out_integ_limit);
     
      out_integ_wz += wzr * Ts * Ki_w_pitch;
      out_integ_wz = limit(out_integ_wz, out_integ_w_limit, -out_integ_w_limit);
      du_compensate1 = out_integ_pitch + K_p_integ_acc * du_pitch; 

	  if (guid_flg==1)  delec0 = du_compensate1 - wz_compensate - 1*out_integ_wz ;
      else    delec0 = du_compensate1 - wz_compensate - 0*out_integ_wz ;
   }

   if (s_s == 4)
      delec0 = delrc0 = 0.;
 

   if (sepflg == 1) {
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
   
// if (( s_s == 3)&& q<0.5 )
  //  {
        // delrc0= limit(delrc0, 10. * d2r, -10. * d2r);
     //   }

}

//-----------------------End stages Gains---------------------

//-----------------------End stages Gains---------------------
/////////////////////////////////////////////////////////////////////////////
void Outputs()
{
  //In rear view>>>  1 & 2 are in right side and 3 & 4 are in left side with clockwise order
  //Actuature + is clockwise 
  //Actuature - is anti-clockwise 
//------------------------------------------------
  if ((m_flag == 0) || (m_flag == 1 && s_s > 1)) {
    delec = 0.;
    //delrc = delac = 0.;

  }
   if (m_flag == 0 || m_flag == 1) {
     delrc = delac = 0.;
        }
  //if(StopCtrlCmd && sepflg==0)//&& s_s<3) 
  //if(StopCtrlCmd && (s_s<3 || sepflg2)) 

 

  double lim=24;
  //if(s_s==6 && q>60)  lim = 20;

   double rudder_limit = lim * d2r - (fabs(delec) + fabs(delac));
  
  //   if (s_s == 2) rudder_limit = lim * d2r - 0.4*(fabs(delec) + fabs(delac));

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
   // 
   delac = limit(delac, aileron_limit, -aileron_limit); // 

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
    if(q>60)  finlim = 20;
  }
  
  dac[0] =  limit(dac[0],finlim,-finlim);
  dac[1] =  limit(dac[1],finlim,-finlim);
  dac[2] =  limit(dac[2],finlim,-finlim);
  dac[3] =  limit(dac[3],finlim,-finlim);
  
//-------------------------------------
/*  if(t<100. && ((_100hz_counter%10)==0))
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
    Dig[j]=2.0475*(de2di(dac[j])-7191.);                            //without actuator
    vOut[j]=Dig[j]*5./4095.;                            //without actuator
    OutVolt(j,vOut[j]);                             //without actuator
    Dig2[j]=de2di(dac[j]);                            //without actuator
    }
   SendFrame(Dig2,4);//with actuator with d2a 

  if(Exteraflg==1)return; //
    

  
return;

}//End of Outputs

float interpol_MH(double m, double a, float mx[11][13])
{
   float h_t[11] = {0., 5.e3, 10.e3, 15.e3, 20.e3, 25.e3, 30.e3, 35.e3, 40.e3, 45.e3, 50.e3};
   float mach_t[13] = {1.5, 3., 4., 5., 6., 7., 8., 9., 10., 11., 12., 13., 14.};

   if (m <= 1.5)  m = 1.5;
   if (m >= 14.)  m = 14.;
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
    //if (t>=1)       //destruct_flg = 1;
    if (s_s ==1)      destruct_flg = 1;
    else          destruct_flg=0;
  }
  else if(destruct_flg==1)
  {   
    //if (t>=10)  
    if(Hme >=5000)      destruct_flg = 2; 
    else          destruct_flg = 1; 
  }
  else if(destruct_flg==2)
  {
    //if (t>=20)  
    if(Xm >=20000)      destruct_flg = 3; 
    else          destruct_flg = 2;
  }       
  else if(destruct_flg>=3)
  {
    //if (t>=80)  
    if(Hme <=15000 && Vym<=0)
    {
      destruct_flg = 4; 
      CWarHead_Cmd=enemyzone;
//      WarHead(CWarHead_Cmd);
    }
    else          
    {
      destruct_flg = 3;
      CWarHead_Cmd=startflight;
//      WarHead(CWarHead_Cmd);
    }
  } 
   
  char str[200];
  sprintf(str," the output is :   %d",destruct_flg);
//  outscreen(1,22,str);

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

double min(double value1, double value2)
{
 return ( (value1 < value2) ? value1 : value2);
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
///////////////////////////////////////////////
//--- Grid axes ---
/*
static const double TBL_Kp[N_QQ][N_MACH] = {
    { 0.0067139139, 0.0048051592, 0.0040320908, 0.0030788659, 0.0023795651, 0.0009591616, 0.0535109746, 0.0535109746 },  // qq=1.0
    { 0.0067139139, 0.0045704301, 0.0039767554, 0.0027686782, 0.0023795651, 0.0010073964, 0.0289001011, 0.0289001011 },  // qq=2.0
    { 0.0065938386, 0.0041602728, 0.0030460602, 0.0027686782, 0.0018027773, 0.0007160555, 0.0178140663, 0.0178140663 },  // qq=3.5
    { 0.0048496093, 0.0038759537, 0.0030788659, 0.0025159652, 0.0015439601, 0.0007160555, 0.0129837407, 0.0129837407 },  // qq=5.0
    { 0.0037476707, 0.0036676918, 0.0024455635, 0.0018718188, 0.0013523127, 0.0007452237, 0.0094311327, 0.0094311327 },  // qq=7.0
    { 0.0033196762, 0.0027723444, 0.0022382752, 0.0018027773, 0.0017138094, 0.0005571109, 0.0054481472, 0.0054481472 },  // qq=10.0
    { 0.0023206997, 0.0025644514, 0.0017533939, 0.0017636244, 0.0010073964, 0.0003469496, 0.0002970357, 0.0036216340 },  // qq=15.0
    { 0.0017533939, 0.0012371152, 0.0012103928, 0.0014641524, 0.0007452237, 0.0008230526, 0.0005042135, 0.0026844488 },  // qq=20.0
    { 0.0013736200, 0.0007860111, 0.0006762465, 0.0005947019, 0.0008369663, 0.0002287861, 0.0001755443, 0.0010635269 },  // qq=30.0
    { 0.0005947019, 0.0003523284, 0.0008369663, 0.0002776061, 0.0002309544, 0.0001752571, 0.0001406311, 0.0005278241 },  // qq=40.0
    { 0.0002276034, 0.0002276034, 0.0003101936, 0.0001842411, 0.0002111390, 0.0001239557, 0.0000855185, 0.0001272916 },  // qq=55.0
    { 0.0002111390, 0.0002111390, 0.0001390963, 0.0001390963, 0.0005823903, 0.0000775880, 0.0000688042, 0.0000407856 },  // qq=70.0
    { 0.0001390963, 0.0001390963, 0.0001052028, 0.0001052028, 0.0000953149, 0.0000723007, 0.0000617899, 0.0000548421 }   // qq=80.0
};

static const double TBL_Ki[N_QQ][N_MACH] = {
    { 0.0026855656, 0.0019220637, 0.0016128363, 0.0015372762, 0.0009943052, 0.0004287356, 0.0214043899, 0.0214043899 },  // qq=1.0
    { 0.0026855656, 0.0018281721, 0.0015907022, 0.0013106701, 0.0009943052, 0.0004284693, 0.0115600404, 0.0115600404 },  // qq=2.0
    { 0.0026375354, 0.0016641091, 0.0015071074, 0.0013106701, 0.0008687067, 0.0003229402, 0.0071256265, 0.0071256265 },  // qq=3.5
    { 0.0019398437, 0.0016195736, 0.0015372762, 0.0010126565, 0.0007205515, 0.0003229402, 0.0051934963, 0.0051934963 },  // qq=5.0
    { 0.0015820320, 0.0014884684, 0.0012558391, 0.0009612113, 0.0005906991, 0.0002999467, 0.0037724531, 0.0037724531 },  // qq=7.0
    { 0.0014293895, 0.0013666280, 0.0008958695, 0.0008687067, 0.0006855237, 0.0002273258, 0.0021792589, 0.0021792589 },  // qq=10.0
    { 0.0009314654, 0.0010257806, 0.0007013576, 0.0007054498, 0.0004284693, 0.0001419529, 0.0001282080, 0.0014486536 },  // qq=15.0
    { 0.0007013576, 0.0005248635, 0.0005422506, 0.0005856610, 0.0002999467, 0.0003292210, 0.0002382108, 0.0010737795 },  // qq=20.0
    { 0.0005494480, 0.0003489571, 0.0002847472, 0.0002378808, 0.0003347865, 0.0000915145, 0.0000716298, 0.0004557061 },  // qq=30.0
    { 0.0002378808, 0.0001409314, 0.0003347865, 0.0001135813, 0.0000923818, 0.0000701029, 0.0000562524, 0.0002442862 },  // qq=40.0
    { 0.0000910414, 0.0000910414, 0.0001486019, 0.0000736964, 0.0000928772, 0.0000495823, 0.0000342074, 0.0000509166 },  // qq=55.0
    { 0.0000928772, 0.0000928772, 0.0000561405, 0.0000561405, 0.0003226358, 0.0000310352, 0.0000275217, 0.0000163142 },  // qq=70.0
    { 0.0000561405, 0.0000561405, 0.0000420811, 0.0000420811, 0.0000381260, 0.0000289203, 0.0000247160, 0.0000225587 }   // qq=80.0
};

static const double TBL_Kw[N_QQ][N_MACH] = {
    { 0.14924147, 0.16626662, 0.12831535, 0.15395455, 0.10618667, 0.09974753, 0.58337706, 0.58337706 },  // qq=1.0
    { 0.14924147, 0.16716301, 0.12698207, 0.13565552, 0.10618667, 0.09459578, 0.43287064, 0.43287064 },  // qq=2.0
    { 0.14538655, 0.16776731, 0.16101736, 0.13565552, 0.12195942, 0.09704364, 0.33933676, 0.33933676 },  // qq=3.5
    { 0.13971052, 0.16126992, 0.15395455, 0.11065000, 0.11954946, 0.09704364, 0.28897012, 0.28897012 },  // qq=5.0
    { 0.16895579, 0.13743979, 0.14570558, 0.13764740, 0.11517638, 0.08722631, 0.24523439, 0.24523439 },  // qq=7.0
    { 0.14616772, 0.14196921, 0.10760602, 0.12195942, 0.08530976, 0.08674957, 0.21835576, 0.21835576 },  // qq=10.0
    { 0.10850101, 0.10096729, 0.10082925, 0.09248284, 0.09459578, 0.07804279, 0.07392705, 0.17776162 },  // qq=15.0
    { 0.10082925, 0.11171381, 0.10722610, 0.08195345, 0.08722631, 0.07289449, 0.08012061, 0.15247154 },  // qq=20.0
    { 0.08042176, 0.09654909, 0.09052395, 0.08566057, 0.07310505, 0.05703446, 0.06006457, 0.11620000 },  // qq=30.0
    { 0.08566057, 0.06821319, 0.07310505, 0.07153536, 0.05718694, 0.05094781, 0.04607433, 0.09361598 },  // qq=40.0
    { 0.05700755, 0.05700755, 0.07662780, 0.05186295, 0.06557243, 0.04319800, 0.03591205, 0.04604144 },  // qq=55.0
    { 0.06557243, 0.06557243, 0.05340259, 0.05340259, 0.07985046, 0.03406002, 0.03239565, 0.02514798 },  // qq=70.0
    { 0.05340259, 0.05340259, 0.03987715, 0.03987715, 0.03778571, 0.03307973, 0.03091919, 0.03054182 }   // qq=80.0
};

static const double TBL_Kiw[N_QQ][N_MACH] = {
    { 0.01492415, 0.01662666, 0.01283153, 0.01539546, 0.01061867, 0.00997475, 0.05833771, 0.05833771 },  // qq=1.0
    { 0.01492415, 0.01671630, 0.01269821, 0.01356555, 0.01061867, 0.00945958, 0.04328706, 0.04328706 },  // qq=2.0
    { 0.01453865, 0.01677673, 0.01610174, 0.01356555, 0.01219594, 0.00970436, 0.03393368, 0.03393368 },  // qq=3.5
    { 0.01397105, 0.01612699, 0.01539546, 0.01106500, 0.01195495, 0.00970436, 0.02889701, 0.02889701 },  // qq=5.0
    { 0.01689558, 0.01374398, 0.01457056, 0.01376474, 0.01151764, 0.00872263, 0.02452344, 0.02452344 },  // qq=7.0
    { 0.01461677, 0.01419692, 0.01076060, 0.01219594, 0.00853098, 0.00867496, 0.02183558, 0.02183558 },  // qq=10.0
    { 0.01085010, 0.01009673, 0.01008292, 0.00924828, 0.00945958, 0.00780428, 0.00739271, 0.01777616 },  // qq=15.0
    { 0.01008292, 0.01117138, 0.01072261, 0.00819534, 0.00872263, 0.00728945, 0.00801206, 0.01524715 },  // qq=20.0
    { 0.00804218, 0.00965491, 0.00905239, 0.00856606, 0.00731051, 0.00570345, 0.00600646, 0.01162000 },  // qq=30.0
    { 0.00856606, 0.00682132, 0.00731051, 0.00715354, 0.00571869, 0.00509478, 0.00460743, 0.00936160 },  // qq=40.0
    { 0.00570076, 0.00570076, 0.00766278, 0.00518629, 0.00655724, 0.00431980, 0.00359121, 0.00460414 },  // qq=55.0
    { 0.00655724, 0.00655724, 0.00534026, 0.00534026, 0.00798505, 0.00340600, 0.00323957, 0.00251480 },  // qq=70.0
    { 0.00534026, 0.00534026, 0.00398771, 0.00398771, 0.00377857, 0.00330797, 0.00309192, 0.00305418 }   // qq=80.0
};

//--- Bilinear interpolation ---
static double interp2d(const double tbl[N_QQ][N_MACH], double qq, double mach1)
{
    // Clamp to grid bounds
    qq   = max(QQ_AXIS[0],   min(QQ_AXIS[N_QQ-1],     qq));
    mach1 = max(MACH_AXIS[0], min(MACH_AXIS[N_MACH-1], mach1));

    // Find qq bracket
    int iq = 0;
    for (int i = 0; i < N_QQ - 1; i++) {
        if (qq >= QQ_AXIS[i] && qq <= QQ_AXIS[i+1]) { iq = i; break; }
        if (i == N_QQ - 2) iq = i;
    }

    // Find Mach bracket
    int im = 0;
    for (int i = 0; i < N_MACH - 1; i++) {
        if (mach1 >= MACH_AXIS[i] && mach1 <= MACH_AXIS[i+1]) { im = i; break; }
        if (i == N_MACH - 2) im = i;
    }

    // Normalized coordinates [0,1]
    double dq = QQ_AXIS[iq+1] - QQ_AXIS[iq];
    double dm = MACH_AXIS[im+1] - MACH_AXIS[im];
    double tq = (dq > 1e-12) ? (qq - QQ_AXIS[iq]) / dq : 0.0;
    double tm = (dm > 1e-12) ? (mach1 - MACH_AXIS[im]) / dm : 0.0;
    tq = max(0.0, min(1.0, tq));
    tm = max(0.0, min(1.0, tm));

    // Bilinear interpolation
    double v00 = tbl[iq  ][im  ];
    double v10 = tbl[iq+1][im  ];
    double v01 = tbl[iq  ][im+1];
    double v11 = tbl[iq+1][im+1];

    return (1-tq)*(1-tm)*v00 + tq*(1-tm)*v10 + (1-tq)*tm*v01 + tq*tm*v11;
}

//--- Main API ---
static GainSet get_gains(double qq, double mach1)
{
    GainSet g;
    g.K_p_integ_accI = interp2d(TBL_Kp,  qq, mach1);
    g.K_i_integ_accI = interp2d(TBL_Ki,  qq, mach1);
    g.K_w_pitchI     = interp2d(TBL_Kw,  qq, mach1);
    g.Ki_w_pitchI    = interp2d(TBL_Kiw, qq, mach1);
    return g;
}

*/