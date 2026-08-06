#include "M273NH.H"
#include"stdafx.h"
#include"MyForm.h"
#include"launch_data.h"
#include "Charact.h"
using namespace simulator_2;
auto sim3 = gcnew MyForm1();
extern double m_old,xer,zer,q_max;
void show_data(int num1)
{ 
	//sim->print_S(num);
	       sim3->Show();
	        if(num1==1)
			{
	       
	       sim3->Refresh();
	       sim3->text_sim->Text = "                             " + "Six Freedom Simulation of R2000 Missile " + "\r\n"; 
		   sim3-> text_sim->Text += "\r\n"+"        " + "Teta_launch=" + (Teta_launch*r2d).ToString("F2")+" deg" + "     " + "Aiming_angle=" + (Aiming_Angle*r2d).ToString("F2")+" deg" + "        " + "Teta0 =" + Teta0.ToString("F3")+" deg"+ "\r\n"; 
		   	sim3-> text_sim->Text += "\r\n"+"                       " + "Range=" + (Range).ToString("F2")+" m " + "         " + "sep_flg =" + sepflg.ToString("F0")+" "+"    "+ "motor_2_flg =" + motor_2_flg.ToString("F0")+  "\r\n"; 
	       sim3-> text_sim->Text += "\r\n\r\n" + "\t" + "time =" + t.ToString("F2")  + "\t"+"x =" + rmf[0].ToString("F3")+"m" + "\t"+"y = "+ hm.ToString("F2")+"m" + "\t" +" z ="+ rmf[2].ToString("F3")+"m" + "\r\n"; 
           sim3->text_sim->Text +="\t"+ "vx =" + vmf[0].ToString("F2") + " m/s" + "\t" + "vy =" + vmf[1].ToString("F2") + " m/s" + "\t" + "vz =" + vmf[2].ToString("F2") + " m/s" + "\r\n";
          // sim3-> text_sim->Text += "      " + "q0 =" + y[9].ToString("F3") + "               " + "q1 =" + y[10].ToString("F3") + "               " + "q2 =" + y[11].ToString("F3") + "\t" + "q3 =" + y[12].ToString("F3") + "     " +  "\r\n";
          // sim3->text_sim->Text += "      " + "del1 =" + y[30].ToString("F2") + " deg" + "\t" + " del2 =" + y[31].ToString("F2") + " deg" + "\t" + "del3 =" + y[32].ToString("F2") + " deg" + "\t" + "del4 =" + y[33].ToString("F2") + " deg" + "\r\n";
          // sim3-> text_sim->Text += "      " + "p =" + y[6].ToString("F3") + " deg/s" + "\t" + "q =" + y[8].ToString("F3") + " deg/s" + "\t" + "r =" + y[7].ToString("F3") + " deg/s" + "\r\n";
           sim3->text_sim->Text += "\t"+ "phi =" + phim.ToString("F3") + " deg" + "\t" + "teta =" + tetam.ToString("F3") + " deg" + "\t" + "psi =" + psim.ToString("F3") + " deg" + "\r\n";
          // sim3->text_sim->Text += "      " + "alpha =" + alfa.ToString("F2") + " deg" + "\t" + "beta =" + beta.ToString("F2") + " deg" + "\t" + "q =" + q.ToString("F1") + " N/Cm2" + "\r\n";
           sim3->text_sim->Text += "\t" + "ax =" + ab[0].ToString("F3") + " g" + "\t" + "ay =" + ab[1].ToString("F3") + " g" + "\t" + "az =" + ab[2].ToString("F1") + " g" + "\r\n";
           //sim3-> text_sim->Text += "      " + "ac_pitch =" + ac_pitch.ToString("F3") + " g" + "\t" + "ayc =" + ayc.ToString("F3") + " g" + "\t" + "mach =" + mach.ToString("F3") + "\r\n\r\n";
		   sim3-> text_sim->Text += "                  " + "X-error =" + Xer.ToString("F1") + " m" + "\t" + "Z-error =" + Zer.ToString("F1") + " m"  + "\r\n";
			}
			 if(num1==2)
			{
			double aa_s,azts,azfs ;
			int aa_m,aa_d,aztm,aztd,azfm,azfd;//ghd
			r2dms(1.e-7, (Az_target ), &aztd, &aztm, &azts);
			r2dms(1.e-7, (Az_target - Aiming_Angle), &azfd, &azfm, &azfs);
			r2dms(1.e-7, (Aiming_Angle), &aa_d, &aa_m, &aa_s);


		   sim3->Refresh();
           sim3->text_sim->Text +="\t"+"      Elevation       =" + (Teta_launch*r2d).ToString("F3") + "\r\n";
           //sim3->text_sim->Text +="\t"+ "      Elevation roket =" + (Teta_launch_rok*r2d).ToString("F3") + "\r\n";
          // sim3->text_sim->Text +="\t"+ "      Azimuth target  =" + (Az_target*r2d).ToString("F3") ;//+ "\r\n";
          // sim3->text_sim->Text +="\t"+ "      Azimuth missile =" + ((Az_target - Aiming_Angle)*r2d).ToString("F3") + "\r\n";
           sim3->text_sim->Text += "\t"+"      Range           =" + (Range).ToString("F3") + "\r\n";
           sim3->text_sim->Text += "\t"+"      Teta0           =" + (Teta0).ToString("F3") + "\r\n";
		   //sim3->text_sim->Text += "\t"+"      Aiming_Angle    =" + (Aiming_Angle*r2d).ToString("F3") + "\r\n";
		   	sim3-> text_sim->Text +=  "\t " + " Azimuth target:    " + aztd.ToString("F0")+" \r "  + aztm.ToString("F0")+" \r " + azts.ToString("F3")+" \r\n " ;
			sim3-> text_sim->Text +=  "\t " + " geodetic fire az:  " + azfd.ToString("F0")+" \r "  + azfm.ToString("F0")+" \r " + azfs.ToString("F3");// +" \r\n" ;
		   sim3-> text_sim->Text +=   "\t " + " Aiming_Angle :     " + aa_d.ToString("F0")+" \r "  + aa_m.ToString("F0")+" \r " + aa_s.ToString("F3") +" \r\n " ;
           sim3->text_sim->Text +="\t"+ "      Time flight     = " + (t).ToString("F3") + "\r\n";
			}
			 if(num1==3)
			{
			//	sim3->Show();
           switch (choice){
	       case 0:  
		   sim3->text_sim->Text += "                             " + "Calculation  L_x "+ "\r\n"; 
		   sim3->Refresh();
		   break;
	       case 1:  gotoxy(31,8);
		   sim3->text_sim->Text += "                             " + "Calculation  L_y "+ "\r\n";
		   sim3->Refresh();
		   break;
	       case 2:  
		   sim3->text_sim->Text += "                             " + "Calculation  L_vx "+ "\r\n";
		   sim3->Refresh();
		   break;
	       case 3: 
		   sim3->text_sim->Text += "                             " + "Calculation  L_vy "+ "\r\n";
		   sim3->Refresh();
		   break;
	       default: break;
           }
           if(choice!=-1)
           {
	       sim3->text_sim->Text += "                             " + "Simulation For Point = "+num + "\r\n"; 
	       sim3->Refresh();
           }
	       sim3->text_sim->Text = "                             " + "Ballistic Parameters Calculation "+ "\r\n";
		   }
		   if(num1==4)
		   {

		   sim3->Refresh();
	       sim3->text_sim->Text += "\r\n\r\n"+"\t"+"     "+ "time =" + stg2 + "\r\n";
           sim3->text_sim->Text += "\t"+"     " + "Lx   =" + L_x.ToString("F4") + "\r\n";
           sim3->text_sim->Text +="\t"+ "     " + "Ly   =" + L_y.ToString("F4") + "\r\n";
           sim3->text_sim->Text +="\t"+ "     " + "Lv   =" + L_v.ToString("F4") + "\r\n";
           sim3->text_sim->Text += "\t"+"     " + "Lgama   =" + L_gama.ToString("F4")+ "\r\n";
			}//*/
			if(num1==5)
			{
		    sim3->Refresh();
	        sim3->text_sim->Text = "                             " + "Six Freedom Simulation of R2000 Missile " + "\r\n"; 
		    sim3-> text_sim->Text += "\r\n"+"    " + "Teta_launch=" + (Teta_launch*r2d).ToString("F2")+" deg" +  "\t"+ "Teta0 =" + Teta0.ToString("F3")+" deg" +  "\t"+ "temp =" + (Temp0 - 273.15).ToString("F3")+ "\t"+ "Hl =" + Hl.ToString("F3")+" m"+"\r\n"; 
		 //  	if(hgv_flg==0)	sim3-> text_sim->Text += "\r\n"+"                   " + "Range=" + (Range).ToString("F2")+" m " + "      " + "sep_flg =" + sepflg.ToString("F0")+" "+"    "+ "motor_2_flg =" + motor_2_flg.ToString("F0")+  "\r\n"; 
	  //     // else			sim3-> text_sim->Text += "\r\n"+"                   " + "Range=" + (Range).ToString("F2")+" m " + "      " + "Range_hgv =" + (Range+hgv_rng*hgv_flg).ToString("F2")+" "+"    "+ "motor_2_flg =" + motor_2_flg.ToString("F0")+  "\r\n"; 
			//else			
				sim3-> text_sim->Text += "\r\n"+"                   " + "Range=" + (Range).ToString("F2")+" m " + "      " + "Range2 =" + (Rng0[TrgtCnt]).ToString("F2")+" "+"    "+ "TrgtCnt =" + TrgtCnt.ToString("F0")+  "\r\n"; 

			sim3-> text_sim->Text += "\r\n" + "\t" + "time =" + t.ToString("F2")  + "\t"+"x =" + rmf[0].ToString("F3")+"m" + "\t"+"y = "+ hm.ToString("F2")+"m" + "\t" +" z ="+ rmf[2].ToString("F3")+"m" + "\r\n"; 
            sim3->text_sim->Text  +="\t"+ "vx =" + vmf[0].ToString("F2") + " m/s" + "\t" + "vy =" + vmf[1].ToString("F2") + " m/s" + "\t" + "vz =" + vmf[2].ToString("F2") + " m/s" + "\r\n";
            sim3-> text_sim->Text +="\t"+ "q0 =" + y[9].ToString("F3") + "               " + "q1 =" + y[10].ToString("F3") + "               " + "q2 =" + y[11].ToString("F3") + "\t" + "q3 =" + y[12].ToString("F3") + "     " +  "\r\n";
            sim3->text_sim->Text  +="\t"+ "del1 =" + y[30].ToString("F2") + " deg" + "\t" + " del2 =" + y[31].ToString("F2") + " deg" + "\t" + "del3 =" + y[32].ToString("F2") + " deg" + "\t" + "del4 =" + y[33].ToString("F2") + " deg" + "\r\n";
            sim3-> text_sim->Text +="\t"+ "p =" + y[6].ToString("F3") + " deg/s" + "\t" + "q =" + y[8].ToString("F3") + " deg/s" + "\t" + "r =" + y[7].ToString("F3") + " deg/s" + "\r\n";
            sim3->text_sim->Text  += "\t"+ "phi =" + (phim*r2d).ToString("F3") + " deg" + "\t" + "teta =" + (tetam*r2d).ToString("F3") + " deg" + "\t" + "psi =" + (psim*r2d).ToString("F3") + " deg" + "\r\n";
            sim3->text_sim->Text  += "\t"+ "alpha =" + alfa.ToString("F2") + " deg" + "\t" + "beta =" + betta.ToString("F2") + " deg" + "\t" + "q =" + q.ToString("F1") + " N/Cm2" + "\r\n";
            sim3->text_sim->Text  +="\t"+ "ax =" + ab[0].ToString("F3") + " g" + "\t" + "ay =" + ab[1].ToString("F3") + " g" + "\t" + "az =" + ab[2].ToString("F1") + " g" + "\r\n";
            sim3-> text_sim->Text +="\t"+ "ac_pitch =" + ac_pitch.ToString("F3") + " g" + "\t" + "ayc =" + ayc.ToString("F3") + " g" + "\t" + "mach =" + mach.ToString("F3") + "\t" + "qmax =" + q_max.ToString("F3") +"\r\n\r\n";//*/
			//sim3-> text_sim->Text += "                  " + "X-error =" + xer.ToString("F1") + " m" + "\t" + "Z-error =" + zer.ToString("F1") + " m"+"Hmax="+m_old.ToString("F1")+" m" + "\r\n";

			}
			if(num1==6)
			{
			sim3->Refresh();
			
		    sim3-> text_sim->Text += "               " + "X-error =" + xer.ToString("F1") + " m" + "\t" + "Z-error =" + zer.ToString("F1") + " m" + "\t" + "Hmax="+m_old.ToString("F1")+" m" + "\r\n";
			if(rocket)
				sim3-> text_sim->Text += "               " + "Total Range =" + (FRange/1000.).ToString("F2") + " km" + "\t" + "slant_range =" + slant_range.ToString("F1") + " m" + "\r\n";

			}
			//if(num1==7)
			//{
			//sim3->Refresh();
		 //   sim3-> text_sim->Text += "\r\n"+"                 " + "MaxR =" + maxR.ToString("F1") + " m" + "\t" + "MinR =" + minR.ToString("F1") + " m""\r\n";

			//}



}

