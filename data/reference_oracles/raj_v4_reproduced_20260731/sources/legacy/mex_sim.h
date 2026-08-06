//#include "f110ah.h"
//#include "MAT_DEF.H"
#include "mex.h"
//#include "f110a.h"
//#include "PSO_files\MEX_MAIN.h"//pso
//#include "PSO_files\PSO_MEX.h"//pso

#include "M273N.CPP"
#include "AERO.CPP"
#include "ATMOSP.CPP"
//#include "SUBGS.CPP"
#include "SUBM.CPP"
#include "SUBMATH.CPP"
#include "SUBNAV.CPP"
#include "SUBSYS.CPP"


#include "TRANS2.CPP"
#include "MAT_DEF.CPP"
#include "MAT_MUL.CPP"
#include "MAT_SUM.CPP"
#include "MAT_TRAN.CPP"

#include "GUIDANCE.CPP"
#include "PILOT.CPP"
//#include "ROTCONV.CPP"
//#include "TRANS2.CPP"//*/

#include "aplt.CPP"
#include "data.CPP"
//#include "SUBGUID.CPP"

//#include "PSO_files\SUBPID.CPP"//pso
//#include "PSO_files\PSO_MEX.CPP"//pso

//#include "source.CPP"
//#################
extern int pid_ts,pid_tf,tune_stg,pid_tune,print,chnl,noise_typ,flg_c,an,tf; 

void PrintOutput();
void show_data(int d);
void show_data(int d)
{
	
}
void MakeZero2();