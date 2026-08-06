// stdafx.h : include file for standard system include files,
// or project specific include files that are used frequently, but
// are changed infrequently
//

#pragma once

/*#include <stdio.h>
#include <io.h>
//#include <dos.h>
#include<string.h>
#include <math.h>*/



/*void getdate(struct date g)
{

}*/





// TODO: reference additional headers your program requires here
 enum CmdDriverBox
{
	SEP_Safe_On          =1,
	SEP_Safe_Off         =2,
	SEP_Cmd_On           =3,
	SEP_Cmd_Off          =4,
	PAYM_Safe_On         =5,
	PAYM_Safe_Off        =6,
	PAYM_Cmd_On          =7,
	PAYM_Cmd_Off         =8,
	igni_Safe_On         =9,
	igni_Safe_Off        =10,
	igni_Cmd_On          =11,
	igni_Cmd_Off         =12
	
};

 enum WarHeadCmnd
 {
	 selfcheck=0,
	 dontcare,
	 load,location,
	 startflight,
	 enemyzone,
	 cancel,nul,
	 changeserial,
	 changeprj
 };
 
 enum WarHeadprj{prj351=0,prj701=1};