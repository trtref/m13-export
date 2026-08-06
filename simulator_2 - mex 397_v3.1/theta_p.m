Teta0=[63.58,62.8,62.38,61.21];
coef=[10.864,8.52,8.7329,7.175];

coef1 = 0.95*(0.9111.*Teta0.*Teta0 -112.13.*Teta0 + 3457.5)
coef = 1.07*(0.9111*Teta0*Teta0 -112.13*Teta0 + 3457.5)
% coef2 = (5.73*Teta0 -374.4) / (Teta0 -64.5)
% cftool(Teta0,coef)
%%
Fit Name: untitled fit 1

Polynomial Curve Fit (poly2)
coef = 0.9111*Teta0*Teta0 -112.13*Teta0 + 3457.5;

Coefficients and 95% Confidence Bounds
      Value   Lower  Upper
p1          NaN      NaN 
p2         NaN      NaN 
p3          NaN      NaN 

Goodness of Fit
           Value
SSE            0 
Rsquare       1 
DFE            0 
Adj R-sq     NaN 
RMSE         NaN 
%%
Fit Name: untitled fit 1

Rational Curve Fit (rat11)
f(x) = (5.7298*Teta0  -374.39) / (Teta0 -64.508)

Coefficients and 95% Confidence Bounds
      Value   Lower  Upper
p1          NaN      NaN 
p2         NaN      NaN 
q1         NaN      NaN 

Goodness of Fit
           Value
SSE            0 
Rsquare       1 
DFE            0 
Adj R-sq     NaN 
RMSE         NaN 

%%
Teta0=[64.3724 ,63.579,62.793,62.38,61.215];
coef0=[11,10.751,9.399,8.7329,7.1]


coef1 = 0.95*(0.116*Teta0.*Teta0 + -12.93*Teta0 + 363.95)
coef2 = (-34.797*Teta0 + 2326.2) / (Teta0.*Teta0 + -132.*Teta0 + 4360.5)
coef = 8.*(0.1*Teta0 -5.)
%%
cftool(Teta0,coef)

Fit Name: untitled fit 1

Polynomial Curve Fit (poly2)
coef = 0.116*Teta0*Teta0 + -12.93*Teta0 + 363.95

Coefficients and 95% Confidence Bounds
     Value    Lower    Upper 
p1     0.116     0.0479     0.1841
p2    -12.93    -21.424    -4.4352
p3    363.95     99.123     628.77

Goodness of Fit
           Value 
SSE              0
Rsquare         1
DFE              1
Adj R-sq         1
RMSE        0.0071

%%%%%%
Fit Name: untitled fit 1

Rational Curve Fit (rat12)
coef = (-34.797*Teta0 + 2326.2) / (Teta0*Teta0 + -132*Teta0 + 4360.5)

Coefficients and 95% Confidence Bounds
      Value    Lower    Upper 
p1    -34.797    -51.786    -17.808
p2     2326.2       1331     3321.4
q1       -132    -132.71    -131.29
q2     4360.5     4319.4     4401.5

Goodness of Fit
           Value 
SSE         0.0001
Rsquare         1
DFE              1
Adj R-sq         1
RMSE        0.0104

%%
Teta=[67,64.3724 ,63.579,62.793,62.38,61.215,54,50];
coef=[14,11,10.751,9.399,8.7329,7.1,2,1]
% Teta0=65
% coef = 0.95*(-34.797*Teta0 + 2326.2) / (Teta0*Teta0 + -132.*Teta0 + 4360.5)

Fit Name: untitled fit 1

Rational Curve Fit (rat23)
coef0= (34.873*Teta0*Teta0 + -1403.8*Teta0 + -41.433) / (Teta0*Teta0*Teta0 + -133.96*Teta0*Teta0 + 4549.1*Teta0 + 277.88)

Coefficients and 95% Confidence Bounds
      Value      Lower       Upper   
p1     34.873         -49942         50012
p2    -1403.8    -6.2396e+09    6.2396e+09
p3    -41.433    -2.5144e+11    2.5144e+11
q1    -133.96    -1.7916e+08    1.7916e+08
q2     4549.1    -2.4011e+10    2.4011e+10
q3     277.88    -8.1647e+11    8.1647e+11

Goodness of Fit
           Value 
SSE         0.3701
Rsquare    0.9974
DFE              2
Adj R-sq    0.9908
RMSE        0.4302
%%
Teta=[67,64.3724 ,63.579,62.793,62.38,61.215,58,54,50];
coef_up=[14,11,10.751,9.399,8.7329,7.1,3.1,3.411,1];
coef_d=[14,11,10.751,9.399,8.7329,7.1,2.2,2,1];

Teta0=57.55
coef00u = 0.8*(-34.797*Teta0 + 2326.2) / (Teta0*Teta0 + -132.*Teta0 + 4360.5)
coef00d = 0.5*(-34.797*Teta0 + 2326.2) / (Teta0*Teta0 + -132.*Teta0 + 4360.5)

coef0u= 0.8*(34.873*Teta0*Teta0 + -1403.8*Teta0 + -41.433) / (Teta0*Teta0*Teta0 + -133.96*Teta0*Teta0 + 4549.1*Teta0 + 277.88)
coef0d= 0.5*(34.873*Teta0*Teta0 + -1403.8*Teta0 + -41.433) / (Teta0*Teta0*Teta0 + -133.96*Teta0*Teta0 + 4549.1*Teta0 + 277.88)