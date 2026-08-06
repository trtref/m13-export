/*#include "nav.h"
#include "navinit.h"
#include "main.h"
#include "fusion.h"//*/
#include"stdafx.h"
#include "guidance.h"

///////////////////////////////////////////////////////////
double Npn=4.3;//1300b_ymn
double impact_angle1=-70.-0,tau_pn1=25.,b_int1=0.,t_old1,Bref1,E_bias,acc_limit,b1;
int kkk1=0;//,kkk=0;
//////////////////////////////////////////////////////////
//double phin,psin,tetan,t_g;
extern mat3x1 g_b;
double mag_g=9.81;//
//double mag_g=9.7942;
/////////////////////321
void t_guid_lab();
extern char GPS_ACTIVE;
double apc1,ayc1;
double bp,bt;
double z_err_in,zm_c,vzm_c,vxzm_c;
double tt=0.,t_2=0.,t_vc=0;
unsigned int CntrAb=0;
int gama_flg=0;
////////////////////321
double t_ramp_gama;
double  delx,dely,delv;
double  delx_org,dely_org,delv_org,vmxy_org;
extern double teta_launch;
double gamac;
//double in_integ_pitch=0., in_integ_gama=0.;//v3
extern double t_z[],z_c[],vz_c[];
extern double t_tet[],teta_c[];
extern double t_pos[],x_pos[], y_pos[], v_pos[] ;
//extern double t_gui,Lx_gui, Ly_gui, Lv_gui,Lgama_gui;z
mat3x1 rtaz,vmaz,rmn_rtn,rme_rte,rme,vmn,rmn;
double Az_t,dRange;
double t_gama=0,gamam,alfa_xy;
//<<<<<<<<<<<<<>>>>>>>>>>
// time var
double Del_tm=0.5;//1.5+0.*2;//ocv14//v25
double Del_t=1000.,t_BeltCmd=1000., t_sep=1000.,t_ign2_cmd=1000;
double t_burn1=30.,t_burn2=80.;//ocv14
double t_ctrl=0.5,t_stg2=55.,kv=1.9,dv_r,tgo=1000.,t_ign2=1000;

int StopCtrlCmd=0,StopCtrlCmd_2=0,PushCmd=0;
double t_StopCtrlCmd=1000.,t_PushCmd=1000.;
int cond1=0,cond2=0,cond3=0,cond4=0;

//flags
int flg_stage=0.;
int sepflg=0,burn_flg=0,flgm_5=0,BeltCmd=0,sepflg2=0;
int  vb = 0,bv=0,burn_flg2=0,flgb_5=0,ss_6=0;
int homing_phase=0,flg_alt_hold,flg_vc,ign2_cmd=0;//
extern int tgt_flg,hgv_flg;
unsigned int gama_cnt=0;

//>>>>>>>>>>>>>>>>>>>>>>>>>
//1300C
double Az_6,Rng_6,z_err, vz_err;
 double TburnOut, VburnOut, TetaburnOut;
double theta_p=0;

double Rng_0,Az_0,tetam_6=0;

int ctrlNo=1;

float t_dive,t_yaw;
double psi_p=0,t_psi0=0,psi_0=0,Aim_coms=0;
//------------- 4sim
extern int nchoice;
extern long int p_count;
//-----------
extern int TrgtCnt;
int flgs_5=0,start_flg=0;
int ign2_5=0,ign2_fb=0,ign2_ok=0,ign2_ok5=0;
int BeltCmd_off=0,PushCmd_off=0,ign2_cmd_off=0;
int enemyzone_flg1=0,enemyzone_flg2=0,enemyzone_5=0;
double enemyzone_t=1000.,t_sep3=1000.;
double ign2_dely=0.1+0.126+0.;//0.13;//+0.26;

int WH_sep2=0,sep_ok5=0,sep_ok=0,bad_sep3_cond=0,sep3_cmd=0,sep3_off=0,psip_flg=0,psip_flg2=0;
//-------
double ancomx_limit=20;
double hc=20.5e3;//16e3;
//double hc=17e3;
double homing_rng = 21e3;//1.15*(32e-9*hc*hc*hc -112e-5*hc*hc + 14.8*hc -27e+3)+1*5e3;//45e3;
double hgv_rng =40e3;// 0.8*0.77*(-1e-7*hc*hc*hc + 45e-4*hc*hc -40*hc + 15.2e+4);//*0.65*1.2;//*0.5047;//-0*120e3;//65e3;
double q6=1.;
int flg_ms1 = 0;
double vm_s1=0, vmxy=0, vmxz=0, err_motor=0,err_vxz = 0,tet_cmps2=0;
int i_s8 = 0, i_s2 = 0, flg_for = 1;
int i_sz8 = 0, i_sz2 = 0, flg_for2 = 1;


int M_stage(void)
{ 
		   if (flg_stage)									return 6;
	if (t < (t_burn1) || (sepflg==0 && guid_flg==0 ))			return 1;

	else if ((q > 0.3 && Vym > 0. &&t<t_stg2) || ( burn_flg2==0&&t<t_stg2 && guid_flg==0 ))			return 2;//v25
//else	if (t < 45) 			return 2;
	else if (q > 0.001 && Vym > 0. && flg_stage == 0)					return 3;
	else if ((Vym < 0. && q>1) || flg_stage == 1) {flg_stage = 1;	return 6;}
	else if (Vym < 0. && q > 0.001)			return 5;
	else								    	return 4;//*/

}

/////////////////////////////////////////////////////////////////
//int sign(double sg);
void AlfaObtain() //1300 not used 
{    
	if(Vxy!=0.)
	alfa_xy = Vym / Vxy ;
	if((fabs(alfa_xy))>1.)
	alfa_xy=1.*sign(alfa_xy);

	alfa_xy = asin(alfa_xy) - tetam ;
	if(fabs(alfa_xy) >= 0.35)  alfa_xy = 0.35 * alfa_xy/fabs(alfa_xy) ;
}//End of AlfaObtain

/////////////////////////////////////////////////////////////////////////////
double M_teta_command(void)
{
 double teta1, Teta00,theta_pr=0,dt_r;
	kv=0.95;
   if(hgv_flg)	kv=1.2;

   if (t_tet[1] < .1)	return (Teta0);

   Teta00 = Teta0;
   if (t < t_tet[0])	return (Teta00);
   if (t<55)
   {
      int i;
    
	  if(flg_vc==0 && s_s==2)//ocv20_060425
	  {
	  			if (guid_flg==0 && Teta0>59.) dv_r=Vm_t-VburnOut+30.;
	  		else if (guid_flg==0 && Teta0>56.) dv_r=Vm_t-VburnOut+20.;
		else if (guid_flg==0 && Teta0>54.) dv_r=Vm_t-VburnOut+25.;
		else     if (guid_flg==1 && Teta0>60.)              dv_r=Vm_t-VburnOut+50.;
		else                   dv_r=Vm_t-VburnOut+0;

		if (Vm_t!=0)	theta_p=((-dv_r/Vm_t)*kv)*r2d;//+dteta_r*kv;//ocv20_060425
		
		if(hgv_flg==0)
		{
			double coef = 8.*(0.1*Teta0 -5.);
			if (guid_flg==0)		coef =4.*(34.873*Teta0*Teta0 + -1403.8*Teta0 + -41.433) / (Teta0*Teta0*Teta0 + -133.96*Teta0*Teta0 + 4549.1*Teta0 + 277.88)*1.;
			else	coef =1.35*(34.873*Teta0*Teta0 + -1403.8*Teta0 + -41.433) / (Teta0*Teta0*Teta0 + -133.96*Teta0*Teta0 + 4549.1*Teta0 + 277.88)*1.;

			if (theta_p <0)//up
			{

				if (guid_flg==1&& Teta0<59)	theta_p*=1.13518*coef;//0.818*coef;//1//2.18//1.18
				else if (guid_flg==1&& Teta0>59.)	theta_p*=0.5508*coef;//0.8508*coef;//1//2.18//1.18
				else if (guid_flg==0 && Teta0<56.)  theta_p*=0.6500814*coef;//1//2.4  
				else if (guid_flg==0 && Teta0<58.)  theta_p*=0.7600814*coef;//1//2.4 
				else if (guid_flg==0 && Teta0<60.5)  theta_p*=0.5400814*coef;//1//2.4  
				else if (guid_flg==0 && Teta0<65)  theta_p*=0.74814*coef;//1//2.4  //1.14814
				else
				{
					if (traject_up==1)	theta_p*=0.2*coef;//mm=1*coef;
					else   theta_p*=0.72*coef;//mm=1*coef;
					if(guid_flg==0 && Teta0>60)	theta_p *=0.6;//0.6; 
				}
			}
			else //if (theta_p >1.7){} //down
			{
				//if (theta_p <0.1 && Teta0>59. && guid_flg==0 )  theta_p*=-3.05*coef;//13
			//	else 
				{
					if (guid_flg==1&& Teta0>60.)	theta_p*=0.305015117*1;//1
					else if (guid_flg==1 && Teta0<60) theta_p*=0.4100*coef;//1
					else if (guid_flg==0 && Teta0<59.4) theta_p*=0.1*coef;//1
					if (guid_flg==0)	theta_p*=0.0*coef;//13
				}

			}
		//	else					theta_p*=0.0;
		}
		else
		{    

			if (guid_flg==1&& Teta0>55. && theta_p <-0.5)   theta_p*=2.39;//1.5;
			else if (theta_p <-0.5)       theta_p*=1.1;//1.5; 
			else if (theta_p>0.0)  theta_p*=0.8;//1.8;     
			else  theta_p*=1.4;//2.0;

       

		}

		theta_p = limit(theta_p,10.,-15.);
		if(Teta0<64 || hgv_flg) 		theta_p = limit(theta_p,10.,-10.);
		
		flg_vc=1;
		t_vc=t;//+ 0.5;
      }

	 if(m_flag<2)	theta_p=0;//4sim
	
	 theta_pr =theta_p;
	 
	  double t_slop;
    if (ign2_stg!=2) t_slop=0.5;
    else if(guid_flg==0 && Teta0>62 ) t_slop=5.5;
    else t_slop=10.5;
   
     if( (t - t_vc) <  t_slop)	theta_pr =1.*( theta_pr*(t-t_vc)/  t_slop);
	
	if (flg_vc)
		Teta00 += theta_pr;

      for (i = 0; t > t_tet[i]; i++);
      i -= 1;
      if (t == t_tet[i])	return (Teta00 + teta_c[i]);//+theta_pr;
	  
      double dx = t_tet[i + 1] - t_tet[i];
      double dy = teta_c[i + 1] - teta_c[i];
      double dt2 = t - t_tet[i];
      return (Teta00 + teta_c[i] + dt2 * dy / dx);
   }
   return 0;
}//End of M_teta_command

////////////////////////////////
double M_teta_command11(void)
{
 if (t_tet[1] < .1)
      return (Teta0);

   double teta1, Teta00, dt2;
   /*
    if(t<10.)
    {
    teta1=(Teta_launch*r2d-Teta0)*sin(((10.-t)/10.)*(M_PI/2.))+Teta0;//-.075*t*t+.75*t;
    Teta00=teta1;
    }
    else// */
   Teta00 = Teta0;

   if (t < 1.)
      return (Teta00);

   if (t <= 68.) {
      int i;
      for (i = 0; t > t_tet[i]; i++);
      i -= 1;
      if (t == t_tet[i])
         return (Teta00 + teta_c[i]);
      double dx = t_tet[i + 1] - t_tet[i];
      double dy = teta_c[i + 1] - teta_c[i];
      double dt2 = t - t_tet[i];
      return (Teta00 + teta_c[i] + dt2 * dy / dx);
   }
   return 0;
}//End of M_teta_command

////////////////////////////////

////////////////////////////////
void Gama_correction(void) {

   static double vm_t = vm;
   double vm_t_2,vm_dot;

   vm_t_2 = vmf[0] * vmf[0] + vmf[1] * vmf[1] + vmf[2] * vmf[2];
   vm_dot = (sqrt(vm_t_2) - vm_t) * 100.;
   vm_t = sqrt(vm_t_2);
   double x0, y0, vm0, vmxy;

   if (s_s > 1 && vm_dot < 0.) {

      int j;
      for (j = 0; t > t_pos[j]; j++);
      j -= 1;
      double dx1 = t_pos[j + 1] - t_pos[j];
      double dy1 = x_pos[j + 1] - x_pos[j];
      double dy2 = y_pos[j + 1] - y_pos[j];
      double dy3 = v_pos[j + 1] - v_pos[j];
      double dt1 = t - t_pos[j];

      x0 = x_pos[j] + dt1 * dy1 / dx1;
      y0 = y_pos[j] + dt1 * dy2 / dx1;
      vm0 = v_pos[j] + dt1 * dy3 / dx1;

      if (t == t_pos[j]) {
         x0 = x_pos[j];
         y0 = y_pos[j];
         vm0 = v_pos[j];
      }

      L_x = Lx_gui[0];
      L_y = Ly_gui[0];
      L_v = Lv_gui[0];
      L_gama = Lgama_gui[0];

      vmxy = sqrt(vmf[0] * vmf[0] + vmf[1] * vmf[1]);
      delx = rmf[0] - x0;
      dely = rmf[1] - y0;
      delv = vmxy - vm0;
      Gama_corec = -(L_v * delv + L_x * delx + L_y * dely) / L_gama;

      if (Gama_corec > .07)
         Gama_corec = .07;
      if (Gama_corec < -.07)
         Gama_corec = -.07;

      if (t < t_ramp_gama + 3. && t >= t_ramp_gama)
         Gama_corec = (Gama_corec / 3.) * (t - t_ramp_gama);

   }
   else {
      Gama_corec = 0.;
      t_ramp_gama = t;
   }

   // Gama_corec = 0.;

}



/////////////////////////////////////////////////////////////////////////////
double M_psi_command(void)
{
 double Psi00,dt_r,Psi0=0.*Aiming_Angle;
 
   double kvz=1.*0.15,dvz_r=0;

   if (t_psi[1] < .1)	return (Psi0);

   Psi00 = Psi0;
   if (t < t_psi[0])	return (Psi00);
   if (t<t_stg2)
   {
      int i;
	  
	  if (s_s==2 )//&& psip_flg2<300)
	  {
		if(psip_flg==0)	
		{
			t_psi0=t;
			psi_0=psim*r2d;
			
		}
		
		dvz_r=Vzm-vzm_c;
		psi_p=((-dvz_r/(Vzm))*kvz)*r2d;
		if(m_flag<2)	psi_p=0;
		
		//if (vxzm_c!=0)	err_vxz = (Vxz - vxzm_c) / vxzm_c; //
		if (vzm_c!=0)	err_vxz = (Vzm - vzm_c) / vzm_c; //
		else 			err_vxz=0;
		if (fabs(err_vxz) < 0.002)	err_vxz = 0.;
		if (fabs(err_vxz) < 0.03)	
		{
			
			//psip_flg2++;
			//if(psip_flg2>=300)err_vxz = 0.;
		}else psip_flg2=0;
		
	  if (err_vxz >= 0)
         Aim_coms = 0.1 * (err_vxz * 100.);
      else
         Aim_coms = 0.1 * (err_vxz * 100.);
      // Aim_coms = -0.15 * (err_vxz * 100.);
      if (m_flag <2)	Aim_coms = 0.;

	  
	 
	  // psi_p=1*(Aiming_Angle * r2d - 1. * Aim_coms);
	   psi_p= -1. * Aim_coms;

	   double t_sps;

	   if (guid_flg==0 && Teta0>59.) t_sps=20.;
	  else t_sps=10.;
	 
	   if((t - t_psi0) < t_sps)	psi_p *=(t-t_psi0)/t_sps;
		psi_p = limit(psi_p,15.,-15.);
		//psi_p *=ramp(t_psi0, t_psi0 + 1, t, 1)+psi_0*ramp(t_psi0, t_psi0 + 1, t, -1);

		//if(psip_flg==0)	
			//printf("\n t : %.2f \t vxzm_c = %.2f \t Aim_coms = %.2f \t err_vxz = %.3f  \t psi_p = %.5f  ",t,vzm_c,Aim_coms,err_vxz*100,psi_p);
		psip_flg=1;
		

	  }
	  
	  if(psip_flg)	Psi00 += psi_p;
	  //else 			t_psip=t;//*/

      for (i = 0; t > t_psi[i]; i++);
      i -= 1;
      if (t == t_psi[i])	return (Psi00 + psi_c[i]);//+theta_pr;
	  
      double dx = t_psi[i + 1] - t_psi[i];
      double dy = psi_c[i + 1] - psi_c[i];

      double dt2 = t - t_psi[i];
			  
      return (Psi00 + psi_c[i] + dt2 * dy / dx);//-err_vxz*100;
   }
   return 0;
}//End of M_psi_command
/////////////////////////////////////////////////////////////////////////////
//for  diving of hgv
void M_acc_pitch_command()
{
	double dx_tr, dy_tr, rxy2,Vnd;
	double qe_dot, Pnbias, Pg;

	dx_tr = rtaz(0,0) ;//Xtrgt - Xm ;
	dy_tr = rtaz(2,0);//Ytrgt - Ym ;

	if(fabs(dx_tr) <= 1.0)   dx_tr = 1.0;
	rxy2 = dx_tr*dx_tr + dy_tr*dy_tr ;
	//if(rxy2 < 10000.)        rxy2 = 10000.;
	if(rxy2 < 500.)        rxy2 = 500.;

	//if((dx_tr<0.0) || (dy_tr>=0.0))
	if(vmaz(0,0)<0.0)
	{
		ac_pitch = 0.0;
		return;
	}
	//qe_dot = (dy_tr*Vxm - dx_tr*Vym) / rxy2 ;
	qe_dot = -(dy_tr*vmaz(0,0) - dx_tr*vmaz(2,0)) / rxy2 ;
	Vnd=sqrt(vmaz(0,0)*vmaz(0,0)+vmaz(2,0)*vmaz(2,0));
 if (hgv_flg==1)  Pg =0.23;
 
	else Pg =0.83;
	Pnbias =cos(tetam);

 	ac_pitch =1.84*(qe_dot*Pg*Vnd  + Pnbias) ;

    acc_limit = q / 0.15;


   if(fabs(ac_pitch) > acc_limit)
	    
		ac_pitch = acc_limit * ac_pitch/fabs(ac_pitch) ;
  // ac_pitch = limit(ac_pitch, 15., -15.);
   ac_pitch = limit(ac_pitch, 35., -35.);
  // ac_pitch = limit(ac_pitch, 15., -15.);

	return;

}//End of M_acc_pitch_command
//------------------------------------------------------------------------

//------------------------------------------------------------------------
void LOS_estimate2()
{
  double dxi,dyi;//,dzi,dVxi,dVyi,dVzi;

  //if(hgv_flg) Npn=2.5;


	dxi = Xtrgt - Xm ;//rtaz(0,0);//Xtrgt - Xm ;//-rmf[0]+rtf[0];//
	dyi = Ytrgt - Ym ;//-rtaz(2,0);//Ytrgt - Ym ;//-rmf[1]+rtf[1];//

	if ((dxi < 0.0) || (dyi > 0.0))//if(vmaz(0,0)<0.0)
	{
		ac_pitch = 0.0;		return;
	} 

	double rxy=sqrt(dxi*dxi+dyi*dyi);
	if(rxy< 500.)   rxy = 500.;
	//if(rxy< 10000.)   rxy = 10000.;//1300b_ymn
	if(fabs(dxi) < 1.0)   dxi = 1.0;
	//if(fabs(vmaz(0,0)) <= 0.01)   vmaz(0,0) = 0.01;

	double teta_l=atan2(dyi,dxi);
	double lambda=teta_l;
	double gama=atan2(Vym,Vxm);
	
	if (guid_flg==1 )
	{ 
			  Npn=4.5;
			   tau_pn1=15;
	}
//	if(guid_flg==1 && Teta0>58) tau_pn1=15;

	
	//
	if ( guid_flg==1 && Teta0>59) tau_pn1=25;

	if(kkk1==0)
	{
	 kkk1=1.;
	 t_old1=t;
	 Bref1=(1.-Npn)*impact_angle1*d2r-gama+Npn*lambda;
	}
  else
	{
		 E_bias=Bref1-b_int1;
		 b1=E_bias/tau_pn1;
	
		
		if ( guid_flg==1 ){acc_limit =1.705309*apc_limit;}
	
		if( fabs(b1)>(acc_limit*mag_g/Vm_t))	b1=b1/fabs(b1)*acc_limit*mag_g/Vm_t;
	 
		b_int1=b_int1+b1*(t-t_old1);
//	 b_int1+=b1*0.01;
		t_old1=t;
	}
	
	double lambda_dot=(-Vm_t*sin(gama-lambda))/rxy;
	double gama_dot=Npn*lambda_dot;
	double ay_com=gama_dot*Vm_t+1.*b1*Vm_t;//am
	mat3x1 Gb(0),g_b(0),Gii=Arr2Mat(Gi);
	Gb = mib * Gii;
  //g_b=C_b_n*g_n;
	// ac_pitch=(ay_com+g_b(2,0))/mag_g;//m351
	//ac_pitch=(ay_com+9.81*cos(tetam))/mag_g;//m302
	
   ac_pitch = (ay_com - 1. * (cos(phim) * Gb(1,0) - sin(phim) * Gb(2,0))) / mag_g;
//
/*
    if (flg_q == 0 )//&& hgv_flg==0) 
	{
		if (q < 30.)					acc_limit *= 1.5;
		else if (q < 60. && q >= 30.)	acc_limit *= 0.258*(q / 60.);
    }//*/
//	if (q < 13&&q>5.)acc_limit =1.29705309*apc_limit;
   ac_pitch = limit(ac_pitch, acc_limit, -acc_limit);
   ac_pitch = limit(ac_pitch, 35., -35.);
     // ac_pitch = limit(ac_pitch, 15., -15.);

	return;
}


/////////////////////////////////////////////////////////////////////////////
//m273x_TacNed_160823//m325xcv11
void M_acc_yaw_command2()
{
	double dx_tr, dz_tr, rxz2,Vne;
	double qe_dot2;

	dx_tr = rtaz(0,0);//Xtrgt - Xm ;
	dz_tr = rtaz(1,0);//Ztrgt - Zm ;

	if(fabs(dx_tr) <= 1.0)   dx_tr = 1.0;
	//  if(fabs(dz_tr) <= 10.0)   dz_tr = 10.0;

	rxz2 = dx_tr*dx_tr + dz_tr*dz_tr ;
	if(rxz2 < 10000.)        rxz2 = 10000.;

	//if(dx_tr<0.0
	if(vmaz(0,0)<0.0)// && ctrlNo!=5)
	{
		ayc = 0.0;
		return;
	}
  //  if(hgv_flg==0 )ayc_limit = q / 3.5;

	Vne=sqrt(vmaz(0,0)*vmaz(0,0)+vmaz(1,0)*vmaz(1,0));
	//qe_dot2 = (dz_tr*Vxm - dx_tr*Vzm) / rxz2 ;
	qe_dot2 = (dz_tr*vmaz(0,0) - dx_tr*vmaz(1,0)) / rxz2 ;

	ayc =0.125*qe_dot2*Vne;
	
	if(hgv_flg==0 && s_s>2)
	{   
		if (guid_flg==1) 		ayc =0.1091034*qe_dot2*Vne;
		else 	ayc =0.100034*qe_dot2*Vne;

	}//*/
	if(hgv_flg==1 && s_s>2)
	{   
		if (guid_flg==1) 		ayc =0.501*qe_dot2*Vne;
		else 	ayc =0.100034*qe_dot2*Vne;

	}

/////////////////
		//ayc_limit = 45/ q ;
		//ayc = .425 * qe_dot2 * Vne;
/////////////////////////////////

/*
    if (flg_q == 0 )//&& hgv_flg==0) 
	{
		if (q < 30.)					ayc_limit *= 0.25;
		else if (q < 60. && q >= 30.)	ayc_limit *= 0.8*(q / 60.);
    }//*/
	if(fabs(ayc) > ayc_limit)     // ayc_limit = q/4.;
		ayc = ayc_limit * ayc/fabs(ayc) ;
	ayc = limit(ayc, 15., -15.);


	return;

}//End of M_acc_pitch_command
/////////////////////////////////////////////////////////////////////////////

void M_acc_yaw_command_0()
{
   double k_guidance_yaw, ac_yaw, k_vz, ac_yaw_limit; // ,z_err,vz_errl;

   if (q < 5.)			k_guidance_yaw = 0.0008;
   else if (q < 55)		k_guidance_yaw = 0.0008 + 1.9208e-5 * (q - 5.);
   else					k_guidance_yaw = 0.0017604;
 k_vz =16.0;//14;//4;
   

   if(hgv_flg==1 && s_s >1.) {


    if(q<15) k_vz = 3.5;//20.;//14;//20.;
    else k_vz = 3.55;//20.;//14;//20.;
          }
   //   if(hgv_flg==1)  k_vz = 11.55;//20.;//14;//20.;

   if (t < t_z[0] || t_z[0] < 0.1)
   {
      zm_c = 0.;
      vzm_c = 0.;
   }

   else if (s_s<3.)////v15
   {
      int i;

      for (i = 0; t > t_z[i]; i++);
      i -= 1;
      if (t == t_z[i]) {
         zm_c = z_c[i];
         vzm_c = vz_c[i];
      }
      else {
         double dx = t_z[i + 1] - t_z[i];
         double dy = z_c[i + 1] - z_c[i];
         double dt = t - t_z[i];
         zm_c = z_c[i] + dt * dy / dx;
         double dx_ = t_z[i + 1] - t_z[i];
         double dy_ = vz_c[i + 1] - vz_c[i];
         vzm_c = vz_c[i] + dt * dy_ / dx_;
      }
   }
   z_err = zm_c - Zm;
   vz_err = k_vz * (vzm_c - Vzm); // *k_vz
  // 
  //if (pik_q == 1)k_guidance_yaw *= 0.5;
   ayc = k_guidance_yaw * (z_err + vz_err);

   ac_yaw_limit = q / 0.8;//30.;//4;//30;//rev
//if (s_s > 1)ac_yaw_limit = q / 1.18;
   if (ac_yaw_limit > 2.3)	ac_yaw_limit = 2.3;
	ayc = limit(ayc, ac_yaw_limit, -ac_yaw_limit);
	
}//End of M_acc_yaw_command
//-----------------------------------------------------

double control_altitude(double altcom)
{
	double AGRAV=mag_g;//9.80675445;		 //standard value of gravity acceleration - m/s^2 
	double SMALL=1e-7;			 	//small real number
	double ancomx,altrate;

	//localizing module-variables
	//input data
	double gainalt=0.05,gainaltrate=1.5*0.05;
	double grav=cos(tetam);
	double altc=Hme;
	double phibdcx=1*phim;
	//altitude rate feedback
	altrate=Vym;
	//acceleration command
	double eh=gainalt*(altcom-altc);
	if(phibdcx==0) phibdcx=SMALL;
	//ancomx=(1./cos(phibdcx))*(gainaltrate*(eh-altrate)+grav)/AGRAV;
	if (q<10&& flg_q)ancomx=2.585957585958*1.126*(gainaltrate*(eh-altrate)+grav)/AGRAV;
	else ancomx=2.53*1.180*(gainaltrate*(eh-altrate)+grav)/AGRAV;
        

       // if (q > 50.)
          {
           acc_limit =1.309*apc_limit;

       if (flg_q == 0 )//&& hgv_flg==0) 
	   {
		if (q < 30.)					acc_limit *= 2.725;
		else if (q < 60. && q >= 30.)	acc_limit *= 0.58*(q / 60.);
        }//*
          ancomx = limit(ancomx, acc_limit, -acc_limit);
  }
//*/
	ancomx = limit(ancomx, 17.5, -17.5)*1.51;//ocv20_060425
	//ancomx = limit(ancomx, 10., -10.);
	
	return ancomx;
}
//-----------------------------------------------------


//////////////321
double ramp(double t0,double tf,double t,double ramp)
//Generate a ramp signal from 't0' to 'tf' according to 't' and 'ramp'
//
//     __1__              |            __1__
//        \               |             /
//			   \             |           /
//     ramp<0 \           |         / ramp>0
//			       \         |       /
//			        --0---   |  --0--
{
	ramp=LIMIT(ramp,1);
	ramp=ramp*(t-t0)/(tf-t0)-floor(ramp-.5)/2.;
	return SAT(ramp,0,1);
}//End of ramp

void NED_guide()
{

  double L2,l2,h2;
   if((GPS_ACTIVE!=0) && (ConvFlag==1))
	  {
		L2=Ffi;l2=Flam;h2=Fh;
		vmn(0,0)=FvN;vmn(1,0)=FvE;vmn(2,0)=FvD;
		NED_Angles = Quat2Euler_n(q_b_n);
  }
 else
  {
    L2=Ifi;l2=Ilam;h2=Ih;
    vmn(0,0)=IvN;vmn(1,0)=IvE;vmn(2,0)=IvD;
	NED_Angles = Quat2Euler_n(q_b_n_ins); 
  }//*/
  
	phin=NED_Angles(0,0);//
	tetan = NED_Angles(1,0);
	psin=NED_Angles(2,0);//
	
	rmn(0,0)=L2;	rmn(1,0)=l2; 	rmn(2,0)=h2;
	//rtn(0,0)=Lattf[TrgtCnt];	rtn(1,0)=Longtf[TrgtCnt];	rtn(2,0)=Htf[TrgtCnt];
  
	rme = nav2cart(rmn);
	rte = nav2cart(rtn);
	
	rme_rte=rte-rme;
	//mat3x1 rml_rtl=rt_l-r_l;
	//rme_rte = ~C_e_l*(rml_rtl);
	// azimuth(h2,L2,l2,Htf[TrgtCnt],Lattf[TrgtCnt],Longtf[TrgtCnt],&Az_t,&dRange);//1300C
	azimuth(rmn(2,0),rmn(0,0),rmn(1,0),rtn(2,0), rtn(0,0), rtn(1,0), &Az_t, &dRange);
	//azimuth(rmn(2,0),rmn(0,0),rmn(1,0),Hl,Ll,Lonl,&Az_0,&Rng_0);
	MATRIXe2n(rmn(0,0),rmn(1,0));
	MATRIXAz2n(Az_t);
	rmn_rtn=me2n*rme_rte;
	rtaz=mAz2n*rmn_rtn;
	vmaz=mAz2n*vmn;
	
	/*
	if(s_s==4 && nchoice==5 && hgv_flg)
	{
	//TrgtCnt=8;
	rtn(0,0)=Lattf[TrgtCnt];	rtn(1,0)=Longtf[TrgtCnt];	rtn(2,0)=Htf[TrgtCnt];
	rte = nav2cart(rtn);

	mat3x1 rt_l = C_e_l * (rte - R0_E);

	Xtrgt=rtf[0]=rt_l(0,0);
	Ytrgt=rtf[1]=rt_l(1,0);
	Ztrgt=rtf[2]=rt_l(2,0);
	}//*/
//------------------------------------

	if(motor_flag || multi_trgts==0) return;
	
 if (s_s==6 && PointsCnt>1 && nchoice > 4 && rocket == 0)
   {
	   tgo = fabs(Slant_Range/Vm_t);
	   int cond1 = ((Vym < 0. && tgt_flg == 0 ) && (hgv_flg==0));
	   int cond2 = ((hgv_flg &&  homing_phase==0) && (tgt_flg==0  || (tgo>(120.) && tgt_flg && Vm_t<(3.*340.)) ) );
	   
		if (cond1 || cond2) 
		{
			int TrgtCntN = Check_targets();
			//TrgtCntN =8;
			// printf("\n TrgtCnt = %d \t TrgtCntN = %d \t noise=%d\n",TrgtCnt,TrgtCntN,noise);

			if(tgt_flg>0 && (TrgtCntN!=TrgtCnt))
			{
				TrgtCnt=TrgtCntN;
				rtn(0,0)=Lattf[TrgtCnt];	rtn(1,0)=Longtf[TrgtCnt];	rtn(2,0)=Htf[TrgtCnt];
				rte= nav2cart(rtn);
				mat3x1 rt_l = C_e_l * (rte - R0_E);

				Xtrgt=rt_l(0,0);
				Ytrgt=rt_l(1,0);
				Ztrgt=rt_l(2,0);
			//	 printf("\n TrgtCnt = %d \t noise=%d\n",TrgtCnt,noise);

			}
		}
	}//*/

	
}
//////////////////////////////////////////////////////////////
//////////////////////////////////////////////////////////////
//ocv20_060425
void Init_guid()
{
	//--------------------------------
	//if (MinMaxRng_flg==0)
	{
		if (Range<(MaxR_stg1+(hgv_rng*hgv_flg)))
		{
			ign2_stg=6;//6;
			q6=3.;
			if(reentry_ign==0)	
			{
				ign2_stg=0;
				impact_angle1=-65;
			}
			guid_flg=1;

			Del_tm=22;
		//	if(gamac_flg)
		//	{
		//		Del_tm=d_j=20;//12.;	//20
		//		//gamac_flg=1;
		//		//q6=1.;
		//	}
			//impact_angle1 = -65;
		}
		else
		{
			ign2_stg=2;
			q6=1.;
			guid_flg=0;
			//if(Range>17e5)	impact_angle1 = -75;
		}
		if(hgv_flg)	q6=1;
		//printf("guid_flg = %d \t noise=%d\n",guid_flg,noise);
	}//*/
//--------------------------------
}
//////////////////////////////////////////////////////////////

void Guidance()
{
	//static float t_dive,t_yaw;
	double  k_5;

//	Init_guid();
	if(t<=t_ctrl )  //return;
	{
	//----------
		Init_guid();//ocv20_060425
	//-----------
		return;
	}
   s_s = M_stage();
  // s_s = stage;
	 AlfaObtain();//1300 not used 
	NED_guide();
	
	if((t > 3.) && (Ab(0,0)> (3.*9.81) ) && (start_flg == 0)) 
	{
      flgs_5 ++;
      if (flgs_5 == 100) 
	  {
        start_flg = 1;
      }
    }
	else  flgs_5 = 0;

	if((t > 18.0) && (Ab(0,0)< (0.*9.81) ) && (burn_flg == 0)) //ocv14
	{
      flgm_5 ++;
      if (flgm_5 == 5) 
	  {
        t_burn1 = t;
		//if (gamac_flg)	t_burn1=(t_burn + tberr);
        burn_flg = 1;
        
      }
    }
	else  flgm_5 = 0;
	
	if ((t > t_ign2 + 7.5) && (sepflg) && ( Ab(0,0) < 1*9.81 ) && (burn_flg2 == 0)) 
	{
	  flgb_5 ++;
      if (flgb_5 == 5) 
	  {
        burn_flg2 = 1;
		t_burn2 = t;
      }
    }
    else flgb_5 = 0;
	

//--------------------------------
	p_count++;//sim

	if(s_s < 3)
	{
		
	 tetac = M_teta_command() * d2r; // +3.5*d2r;
	 psic = M_psi_command() * d2r; // +3.5*d2r;

	 if (t < 1.)			du_pitch = 0.0;
	 else if (t < 10.0)		du_pitch = ((tetac - tetam)*(t - 1.0)) /9.0;
	 else					du_pitch = tetac - tetam;

	// if( (t - t_vc) < 0.5 && flg_vc)	du_pitch =1.*( du_pitch*(t-t_vc)/ 0.5);

	  M_acc_yaw_command_0();
	  //if(s_s>1)	M_acc_yaw_command2();
      du_yaw = -ayc + Azb_filter;
	  
	 if (psic_flg==1 ||(psic_flg==2 && s_s==2)) 
	 {
		 du_yaw = psic - psim;
	 }
	 
	  t_2=t;
	  
	}
	else if (s_s == 3 || s_s == 5) 
	{
	  du_pitch = -alfa_g ;
	  du_yaw = -beta_g ;
	  if( (t - t_2) <= 2 && s_s==3)	
	  {
	  	if (guid_flg==0)
	  	{
	  		du_pitch =1.*( du_pitch*(t-t_2)/ 2);
		  du_yaw =1.*( du_yaw*(t-t_2)/ 2);
	  	}
		  else{
              du_pitch =1.*( du_pitch*(t-t_2)/ 2);
		  du_yaw =1.*( du_yaw*(t-t_2)/ 2);


		  }
	  }
	}
	else if (s_s == 6) 
	{
	  if (ss_6 == 0) 
	  {
		  //printf("\n ss_6 = %d  \t noise=%d\n",ss_6,noise);
         t_dive = t;
		 azimuth(rmn(2,0),rmn(0,0),rmn(1,0),Hl,Ll,Lonl,&Az_6,&Rng_6);
         ss_6 = 1;
		 tetam_6=tetam*r2d;
		
      } 
	  if (t < t_dive + 3.)	k_5 = (t - t_dive) / 3.;
	  else					k_5 = 1.;
      
	   M_acc_yaw_command2();
	   if(stg6_guid ||hgv_flg)	
		   M_acc_pitch_command();
	   else
	   LOS_estimate2();//Imp_Angle2() ;
	   //LOS_estimate22();//Imp_Angle2() ;
	   
  	if( hgv_flg)
	{
		  cond1=0,cond2=0,cond3=0,cond4=0;
		  azimuth(rmn(2,0),rmn(0,0),rmn(1,0),Hl,Ll,Lonl,&Az_0,&Rng_0);

		  cond1=1*((fabs(Rng_0-Rng_6)>20.e3)  && tgo<=30.);
		  cond2=1*((Slant_Range<1.*1.2*homing_rng && tgo<=1.15*35.) );
		  cond3=((Vm_t<2.*340) );//&& tgt_flg);//*/

		  if( (cond1 || cond2 || cond3) && homing_phase==0 )
		  {
			homing_phase = 1;
			printf("t : %.2f \t noise : %d \t cond1 : %d \t cond2 : %d \t cond3 : %d \t tgo : %.2f \n",t,noise,cond1,cond2,cond3,tgo);
		  }
		
		   //M_acc_yaw_command22();
		  if(homing_phase)	
		  {
			  double t_sm = 3.;
	//		 M_acc_pitch_command();
			
			if( (t - tt) <= t_sm )	
				ac_pitch =1.*( ac_pitch*(t-tt)/ t_sm)+(apc1*(t_sm-t+tt)/t_sm);
		  }
		  else	
		  {
			ac_pitch= control_altitude( hc);
			apc1=ac_pitch;
			tt = t;
		  }
	  }
		
		du_pitch = ac_pitch * k_5 - Ayb_filter; // 13
		du_yaw = -ayc * k_5 + Azb_filter;
	}		
	return;
}

//////////////////////////////////////////////////////////////
void Sep_func()
{
//-------------- seperation & ignation conditions

	if(t<5. || start_flg==0)	return;
if ( ((q < 0.3)||(t >= 80.0)||(Vym < 0.0)) && (StopCtrlCmd == 0 && sepflg==0)) 
	//if (t>(t_burn1+d_j) && (StopCtrlCmd_2 == 0 && sepflg==0) ) 
	//if (t>(t_burn1+Del_tm) && (StopCtrlCmd == 0 && sepflg==0) ) 
	{
		StopCtrlCmd=1;
		t_StopCtrlCmd=t;
		StopCtrlCmd_2=1;
		
		//printf("\n t : %.2f \t \n",t);

	}
	
	if ((t>(t_StopCtrlCmd+0.03) && StopCtrlCmd_2) && BeltCmd == 0 ) 
	{
		BeltCmd = 1;
		t_BeltCmd = t;
	}

	if ( (t>=(t_BeltCmd+0.05) /*|| sep_fb>0*/) && (BeltCmd && PushCmd == 0)  )
	{

		PushCmd = 1;
		t_PushCmd = t;
	}
	
	//if (PushCmd && ign2_cmd==0 && (s_s==ign2_stg /*&& Range>MaxR_stg1*/))//1200
	if (PushCmd && ign2_cmd==0 && (s_s==ign2_stg  ))//1200
	{
		//printf(" ign2_stg = %d \t s_s = %d \t t=%.2f\t t_sep=%.2f\t Range=%.2f\t MaxR_stg1=%.2f\n",ign2_stg,s_s,t,t_sep,Range/1e3,MaxR_stg1/1e3);

		ign2_cmd = 1;
		t_ign2 = t;
		
		if((vb==0 && l_flag==0)	||(m_flag==2))
		//if(m_flag==2)	
			Del_t = t+ign2_dely;//sim//*/
		vb = 1;
	}

	if ( (t>(t_PushCmd+0.0) && PushCmd) && sepflg == 0 )//0.3
	{
		sepflg = 1;
		t_sep = t;
		//vb = 1;
				//printf(" ign2_stg = %d \t s_s = %d \t t=%.2f\t t_sep=%.2f\t Range=%.2f\t MaxR_stg1=%.2f\n",ign2_stg,s_s,t,t_sep,Range/1e3,MaxR_stg1/1e3);

		/*
		if(Ab(0,0) >= (1.*9.81))
		{
			sep_ok5++;
			if (sep_ok5>=3)	sep_ok=1;
		}
		else sep_ok5=0;
		
		if (sep_ok || ign2_ok|| t>(t_PushCmd+0.5))//*/
			StopCtrlCmd = 0;
	}
	//if ( (t>(t_PushCmd+0.3) && StopCtrlCmd) && sepflg  )	StopCtrlCmd = 0;
//-----
//v14

	if ( (t>(t_ign2+4+0.) && ign2_cmd) && s_s==ign2_stg  && ign2_ok==0)//ign2_ok5<5)
	{
		if(Ab(0,0) < (0.5*9.81))	
		{
			ign2_cmd =0; 
			BeltCmd = PushCmd = 0;
			ign2_cmd_off=BeltCmd_off=PushCmd_off=0;
			ign2_ok5=0;
			
			for (int j = 0; j < 5; j++)
			{
				SetDriverBoxCmd(SEP_Safe_On);
				SetDriverBoxCmd(PAYM_Safe_On);
				SetDriverBoxCmd(igni_Safe_On);
			}
			
		}
		else 
		{
			ign2_ok5++;
			if (ign2_ok5>=10)	ign2_ok=1;
		}
	}//*/
//-------------- sep 3

	if (WH_sep && t>(t_sep+2.) && bad_sep3_cond==0 && sep3_off==0)
	{
		
		if(s_s>3 )
		{
			if (sep3_cmd==0)
			{
				if (fabs(vzm_c - Vzm) >20. )	
					bad_sep3_cond++;
				else 
				{
					SetDriverBoxCmd(igni_Safe_On);
					t_sep3=t;
					sep3_cmd=1;
					sepflg2 = 1;
					StopCtrlCmd=1;
				}
			}
		//--
			if (t>t_sep3 && sep3_cmd)
			{
				for (int j = 0; j < 5; j++)
					SetDriverBoxCmd(igni_Cmd_On);//v131
			}

		}
		//else if ((t-GGdt)>=4. && s_s==2)	bad_sep3_cond++;
		
		//--
		if ((t>t_sep3+0.5 && sep3_cmd) || bad_sep3_cond)
		{
			SetDriverBoxCmd(igni_Safe_Off);
			SetDriverBoxCmd(igni_Cmd_Off);	
			sep3_off=1;
		}
	}
//----------------- switch gpio off
	/*
	if(BeltCmd && t>=t_BeltCmd+0.1)
	{
		SetDriverBoxCmd(SEP_Safe_Off);
		SetDriverBoxCmd(SEP_Cmd_Off);	
	}	//*/
	
	if(s_s>2 || ((PushCmd && t>=t_PushCmd+0.2) || ign2_ok))
	//if(ign2_ok && BeltCmd_off<5)
	{
		SetDriverBoxCmd(PAYM_Safe_Off);
		SetDriverBoxCmd(PAYM_Cmd_Off);
		SetDriverBoxCmd(SEP_Safe_Off);
		SetDriverBoxCmd(SEP_Cmd_Off);
		
		if (WH_sep==0 && guid_flg==0)	
		{
			SetDriverBoxCmd(igni_Safe_Off);
			SetDriverBoxCmd(igni_Cmd_Off);	
		}	
		
		BeltCmd_off++;
	}
//------------------------ warhead conditions
		//v14
		if(Vym<0 && Slant_Range<3e5 && s_s>2)
		{
			enemyzone_flg1=1;
		}
		if(enemyzone_flg1 && enemyzone_flg2 && (t >= enemyzone_t+8.))//(s_s==6 && Hme<25e3))
		{
			CWarHead_Cmd=enemyzone;
			WarHead(CWarHead_Cmd);
		}
		else if(ign2_cmd||t>40)
		{
			CWarHead_Cmd=startflight;
			WarHead(CWarHead_Cmd);
		}
		
		/* if(t>20)
		{
			CWarHead_Cmd=startflight;
			WarHead(CWarHead_Cmd);
		}
		if(t>40)
		{
			CWarHead_Cmd=enemyzone;
			WarHead(CWarHead_Cmd);
		}//*/
	if(enemyzone_flg1 && (Ab(0,0) <= (-1.5*9.81) ) && (enemyzone_flg2 == 0)) //ocv14
	{
      enemyzone_5 ++;
      if (enemyzone_5 == 5) 
	  {
        enemyzone_flg2 = 1;
        enemyzone_t=t;
      }
    }else  enemyzone_5 = 0;
 
}


int Check_targets()
{
	int  cnt2=0,cnt1=0,idx=TrgtCnt;
	//mat3x1 rt_l0,rte0,rtl_rml;
		
	if(((Vm_t>(5.*340) && tgt_flg==0 ) || homing_phase) && hgv_flg)	return TrgtCnt;
	else
	{
	for (int j = 0; j < PointsCnt+1; j++)// +1 of (TrgtCnt 0 index)//g
	{

		//int i=cnt2;
		mat3x1 rte0 = nav2cart(Lattf[j],Longtf[j], Htf[j]);

		mat3x1 rt_l0 = C_e_l * (rte0 - R0_E);
		double rt_l_Norm = rt_l0.Norm();
		
		if(rt_l_Norm >1e6  && rt_l_Norm<3e6)
		{
			//tgo = (Slant_Range/Vm_t);
			mat3x1 rtl_rml = rt_l0-r_l;
			
			double SlantR = rtl_rml.Norm();//R;
			double vmxz0 = sqrt(Vxm * Vxm + Vzm * Vzm);
			double rxz0 = sqrt(rtl_rml(0,0)*rtl_rml(0,0) + rtl_rml(2,0) *rtl_rml(2,0));
			double t2go_xz = (rxz0/vmxz0);

			if(hgv_flg)	ratio_m[cnt2] =1*fabs(50.-t2go_xz)+(fabs(rtl_rml(2,0)/SlantR))*50.;//50;	
			else		ratio_m[cnt2] =1*fabs(25.-t2go_xz)+(fabs(rtl_rml(2,0)/SlantR))*50.;//50;
			cnt2++;
		}

	}

		idx = MinId(cnt2,ratio_m);

		mat3x1 rte0= nav2cart(Lattf[idx],Longtf[idx], Htf[idx]);
		mat3x1 rt_l0 = C_e_l * (rte0 - R0_E);

		//azimuth(Htf[TrgtCnt], Lattf[TrgtCnt], Longtf[TrgtCnt], Htf[idx], Lattf[idx], Longtf[idx], &az, &Range2);

		tgt_flg++;

		if(TrgtCnt == idx || (ctrlNo==4) || (rt_l0.Norm()<3e3))	return TrgtCnt;
		else													return idx;//TrgtCnt;
		//return TrgtCnt;

	}
}


int MinId(int no,double inp[])
{
	double val = inp[0];
	int idx = 0;

	for (int i=0; i<no; i++) 
	{
		if(inp[i]<val)
		{
			val = inp[i];
			idx = i;
		}
	}
	return idx;
}

