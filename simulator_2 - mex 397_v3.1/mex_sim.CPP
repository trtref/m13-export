

//#include "source.CPP"
#include <sys/stat.h>
#include <string.h>
#include <stdlib.h>
#include <direct.h>
//#include <windows.h>
#include "mex_sim.h"

#include <signal.h>
volatile sig_atomic_t interrupt_received = 0;

void sigint_handler(int signum) {
    interrupt_received = 1;
}//*/
/////////////////////////
 FILE *err_file,*sourceFile;
 int pid_ts,pid_tf,tune_stg,pid_tune,print,chnl,noise_typ,flg_c;//,an,tf;
 int n_inp,ng;
 double * gains;//,erre[3];
 int fp ;
  double *inp;//,*y;
//extern int log_cnt_old;
int ColNo,RowNo;
char *ChnlName;
//-------------------------
char *FoP,*FiP;
 char *GuidFiles[]={
	"tetac.dat",
	"psic.dat",
	"zm.dat",
	"position.dat",
	"guidance.dat",
	"sl1.dat",
	"BurnOutVelocity.dat"
	,"Available_targets.dat"
};

 char *InitFiles[]={
	"char.dat",
	"laun.dat",
	"error.dat",
	"target3.dat"
};
//------------------------------
//////////////
//long int out_cnt=0,ct=0;
//int pid_tune = 0;
int nR = 0,tnR=0,tnR2=0;//pso_131222
float * errMatrix,*tele,*tele2;
int err_frq = 20;
int pls_frq = 100;//100;//50;
int Nvar2,t2_ct=0;
double data[100];
extern double Range0,bearing;
extern int hgv_flg;
int R_cnt=0,nchoice2=5;

//int TrgtIdx []={2,3,8,10,11,12,7};//[2069.,2045.,2000.,1973.,9137. ,1908]
//int TrgtIdx []={7,24,8,10,11,12,0,4,8,10,11,12};//[1950.,2045.,2000.,1973.,9137. ,1908,2013.,1972.,1936.,1910. ,1875,1845]
//int LaunIdx []={20,1,1,1,1,1,20,20,20,20,20,20};//[1950.,2045.,2000.,1973.,9137. ,1908,2013.,1972.,1936.,1910. ,1875,1845]

int LaunIdx []={2,2,2,2,2,2,2,2,2,2,2,2,2,2,2};
int TrgtIdx []={1,2,3,4,5,6,7,8,9,10,11,12,13,14};//[1927.1897,1882,1856,1821,1791]



void mexFunction( int nlhs, mxArray *plhs[],int nrhs, const mxArray *prhs[] )
{
	//printf("\n\t\t\t\t begining of mexFunction\n ");

	/* Set up interrupt signal handler */
    signal(SIGINT, sigint_handler);
	
	MakeZero();
	//MakeZero2();
	out_cnt=ct=cnt1=0;
	tfinal=1000.;
	//pso_131222
	mwSize err_nRows;
	mwSize err_nCols;
	mwSize pls_nRows;
	mwSize pls_nCols;
	mwSize pls_nCols2;
	
	err_nCols = 10.;// number the columms of output matrix
	pls_nCols = N_to_save+10;
	pls_nCols2=10;

  //char ans[80];
//////////////////////
const mxArray *SimStrct = prhs[0];
int NumFields = mxGetNumberOfFields(SimStrct);
  
  nchoice		= (int)mxGetScalar(mxGetField(SimStrct,0,"nchoice")) ;//(int)inp[0];
  pid_ts 		= (int)mxGetScalar(mxGetField(SimStrct,0,"Ts")) ;//(int)inp[1];
  pid_tf 		= (int)mxGetScalar(mxGetField(SimStrct,0,"Tf")) ;//(int)inp[2];
  flg_c 		= (int)mxGetScalar(mxGetField(SimStrct,0,"CtrlFlg")) ;//(int)inp[3];
  flg 			= (int)mxGetScalar(mxGetField(SimStrct,0,"flg")) ;//(int)inp[4];
  hgv_flg 			= (int)mxGetScalar(mxGetField(SimStrct,0,"HGV")) ;//(int)inp[5];
  tf 			= (int)mxGetScalar(mxGetField(SimStrct,0,"TipOff")) ;//(int)inp[6];
  noise 		= (int)mxGetScalar(mxGetField(SimStrct,0,"NoiseChoice")) ;//(int)inp[7];
  pid_tune 		= (int)mxGetScalar(mxGetField(SimStrct,0,"PIDTuneFlg")) ;//(int)inp[8];
  tune_stg 		= (int)mxGetScalar(mxGetField(SimStrct,0,"Stage")) ;//(int)inp[9];
  print 		= (int)mxGetScalar(mxGetField(SimStrct,0,"PrintFlg")) ;//(int)inp[10];
  chnl			= (int)mxGetScalar(mxGetField(SimStrct,0,"Channel")) ;//(int)inp[11];
  noise_typ		= (int)mxGetScalar(mxGetField(SimStrct,0,"RangeChoice")) ;//(int)inp[12];//*/
  TrgtCnt0		= (int)mxGetScalar(mxGetField(SimStrct,0,"TrgtCnt0")) ;//(int)inp[12];//*/
  launp0		= (int)mxGetScalar(mxGetField(SimStrct,0,"launp0")) ;//(int)inp[12];//*/
  multi_trgts		= (int)mxGetScalar(mxGetField(SimStrct,0,"MultiTrgt")) ;//(int)inp[12];//*/
  stg6_guid	= (int)mxGetScalar(mxGetField(SimStrct,0,"Stg6Guid")) ;//(int)inp[12];//*/
  reentry_ign	= (int)mxGetScalar(mxGetField(SimStrct,0,"ReentryIgn")) ;//(int)inp[12];//*/
    thr_flg	= (int)mxGetScalar(mxGetField(SimStrct,0,"thr_type")) ;//(int)inp[12];//*/
  //ChnlName		= mxArrayToString(mxGetField(SimStrct,0,"ChnlName")) ;//(int)inp[12];//*/
	
	nchoice2=nchoice;

  //printf("\n  in the beginning \n");
  
  // Assign pointers to each input and output. 
  //inp = mxGetPr(prhs[0]);//x = mxGetScalar(prhs[0]);
 // n_inp = mxGetM(prhs[0]);
 // set number of gains
  ng = mxGetM(prhs[1]);
  ColNo = mxGetN(prhs[1]);
 // set gains index list pointer
  gains = mxGetPr(prhs[1]);
  ////Nvar2 = (int)mxGetPr(prhs[2]);
	//	   printf("\n Nvar2 = %d  \n",Nvar2);

	//printf("\n\t\t\t\t begining of mexFunction line 190\n ");

	
	if(nchoice!=5)
	{
		//print=pid_tune=pid_ts=noise=flg_c=0;
		//pid_tf 	= 1000.;//(int)inp[2];

		pid_ts 	= 0;//(int)inp[1];
		pid_tf 	= 1000.;//(int)inp[2];
		flg_c 	= 1;//(int)inp[3];
		flg 		= 3;//(int)inp[4];
		an 		= 0;//(int)inp[5];
		tf 		= 0;//(int)inp[6];
		noise 	= 0;//(int)inp[7];
		pid_tune 	= 0;//(int)inp[8];
		tune_stg 	= 4;//(int)inp[9];
		print 	= 0;//(int)inp[10];
		chnl		= 0;//(int)inp[11];
		//noise_typ		= 0;//(int)inp[12];
		//f_dist2 =f_dist=0;//an;
	}
//	if(noise_typ>0)	
	//TrgtCnt0=noise_typ;
	//TrgtCnt0=TrgtIdx[noise_typ-1];
	//if(choose_point!=0)Range0 = gains[0];
	//if(TrgtCnt0==7)	
		//launp0 =LaunIdx[noise_typ-1];//20;
	//	launp0 =LaunIdx[noise_typ-1];//20;
	
	tfinal = pid_tf;
	//flg = noise;

	//if (noise==0)		{flg = 3;		K_test=1.;}
	//else if (noise<4)	{flg = noise;	K_test=0.6;}
	//else if(noise<7)	{flg = noise-3;	K_test=1.3;}
	



//pso_131222
	err_nRows = (int)pid_tf*100.;
	err_nRows = (int)pid_tf*err_frq;
	err_nRows = (int)((pid_tf-pid_ts)+5)*err_frq;
	pls_nRows = (int)(pid_tf+10)*pls_frq;
	//pls_nRows = (int)(pid_tf+10)*pls_frq*30;
	
	nR = err_nRows;
	tnR = pls_nRows;
	tnR2 = 100;//pls_nRows;
///########################################### intilize the output matrix
		plhs[0] = mxCreateNumericMatrix(err_nRows,err_nCols,mxSINGLE_CLASS,mxREAL);
		plhs[1] = mxCreateNumericMatrix(pls_nRows,pls_nCols,mxSINGLE_CLASS,mxREAL);
		errMatrix = (float *)mxGetPr(plhs[0]);
		tele = (float *)mxGetPr(plhs[1]);
///###########################################
	rocket=!flg_c;
	
	FoP= CreateForderPath(launp0,TrgtCnt0,hgv_flg);
	//printf("\n FoP : %s\n ",FoP);

	if(nchoice==3)
	{
		
		for (int i = 0; i < 4; i++)
		{
			if(CopyFile(FoP,InitFiles[i],1)==0)
			{
				printf("\n\error CopyFile InitFiles : %s\n ",InitFiles[i]);
				return;
			}
		}
	}
	
	
	if(nchoice==5)
	{
		int NotFound=0;
		
		for (int i = 0; i < 3; i++)
		{
			sourceFile=fopen(getFilePath(InitFiles[i],FoP), "r");
			
			if (sourceFile==NULL)
			{
				printf("\n %s file not found \n ",getFilePath(InitFiles[i],FoP));
				NotFound=1;
			}//
		}
		
		for (int i = 0; i < 8; i++)
		{
			sourceFile=fopen(getFilePath(GuidFiles[i],FoP), "r");
			if (sourceFile==NULL)
			{
				printf("\n %s file not found \n ",GuidFiles[i]);
				NotFound=2;
			}
		}//*/
		
		if (NotFound)	return;
		
		strcpy(def0,getFilePath(InitFiles[0],FoP));
		strcpy(def1,getFilePath(InitFiles[1],FoP));
		strcpy(def2,getFilePath(InitFiles[2],FoP));//*/
		
		//printf("\n\def1 : %s\n ",def1);
		//printf("\n\def0 : %s\n ",def0);
		//printf("\n\FoP : %s\n ",FoP);
	}//*/
///###########################################
	main1();
///###########################################
	//printf("f_flag=%d \t nchoice=%d\n",f_flag,nchoice);
	//if(f_flag==2)
	if(nchoice2==3||nchoice2==4)
	{
		for (int i = 0; i < 4; i++)
		{
		if(CopyFile(FoP,InitFiles[i],1)==0)
			printf("\n\error CopyFile InitFiles : %s\n ",InitFiles[i]);
		}
		
		for (int i = 0; i < 8; i++)
		{
		if(CopyFile(FoP,GuidFiles[i],1)==0)
			printf("\n\error CopyFile GuidFiles : %s\n ",GuidFiles[i]);
		}
	}//*/
//--------------------------------

//printf("flg=%d,K_test=%.2f",flg,K_test);
//----------------

	
}

void PrintOutput2()
{
 // m_flagm=1;
 //if (l_flag==1)
   if(nchoice==5&&(sim_count%(freq*100/pls_frq))==0)
	//if(nchoice==5&&(pid_tune==0 || print==1)&&((sim_count%(100/pls_frq))==0||t<1))

  {
	int R_cnt=0;
	for (int i = 0; i < N_to_save; i++)
	{
		tele[cnt1+(R_cnt++)*tnR]=O_vec[i];
		
	}
	ct++;
	cnt1++;
	}
}
void PrintOutput()
{
 // m_flagm=1;
   if(nchoice==5&&(pid_tune==0 || print==1)&&(sim_count%(freq*100/pls_frq))==0 && t>0.001)
	//if(nchoice==5&&(pid_tune==0 || print==1)&&((sim_count%(100/pls_frq))==0||t<1))
  {
	int cnt2=0;
	for (int i = 0; i < N_to_save; i++)
	{
		tele[cnt1+(cnt2++)*tnR]=O_vec[i];
		
	}
	ct++;
	cnt1++;
	}
}
